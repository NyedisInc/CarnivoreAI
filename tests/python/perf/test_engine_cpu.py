
from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_engcpu_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_engcpu_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.api import catalog_routes
from src.core import composition
from src.core.catalog.index_cache import IndexSnapshot
from src.core.catalog.index_state import RevocationStore
from src.core.catalog.revocation import RevocationRef
from src.core.catalog.services import build_catalog_services
from src.core.catalog.trust_root import production_trust_root
from src.core.catalog.verify_types import VerifiedIndex
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.pack.rollup_import import v2_export
from src.core.provider_ledger import keychain
from src.core.tmux_backend import TmuxBackend
from src.core.tmux_control.reader import close_readers, control_run
from src.core.tmux_transport.local import never_starts_server
from src.models.catalog import CatalogItem, ItemCard, ItemFrontMatter, ItemVersion, SignatureBlock, SourceRef
from tests.socket_guard import derive_test_socket

macos_spawn = pytest.mark.skipif(sys.platform != "darwin" or not getattr(subprocess, "_USE_POSIX_SPAWN", False),
                                 reason="the posix_spawn fast path is the macOS one being measured")


@pytest.fixture
def started(monkeypatch) -> List[str]:
    seen: List[str] = []
    real_fork, real_spawn = subprocess._fork_exec, os.posix_spawn

    def name(argv: Any) -> str:
        words = [w.decode() if isinstance(w, bytes) else str(w) for w in argv]
        program = os.path.basename(words[0])
        return program if program != "tmux" else f"tmux {next((w for w in words[3:] if not w.startswith('-')), '-V')}"

    def fork(*args: Any) -> int:
        seen.append(f"fork {name(args[0])}")
        return real_fork(*args)

    def spawn(path: str, argv: Any, env: Any, **kwargs: Any) -> int:
        seen.append(f"spawn {name(argv)}")
        return real_spawn(path, argv, env, **kwargs)

    monkeypatch.setattr(subprocess, "_fork_exec", fork)
    monkeypatch.setattr(os, "posix_spawn", spawn)
    return seen


@macos_spawn
@pytest.mark.skipif(shutil.which("tmux") is None, reason="real tmux binary not available")
def test_attach_and_repaint_start_no_child_and_resize_never_forks(started, monkeypatch) -> None:
    sock = derive_test_socket("enginecpu")
    subprocess.run(["tmux", "-L", sock, "new-session", "-d", "-s", "cloude_ec", "-x", "90", "-y", "20",
                    "printf '\\033[31mred\\033[0m caf\\303\\251 \\346\\227\\245 ;\\n'; exec sleep 60"], check=True)
    try:
        backend = TmuxBackend.for_external(session_name="cloude_ec", on_output=None,
                                           working_dir=Path(tempfile.gettempdir()), socket_name=sock)
        deadline = time.monotonic() + 30
        while control_run(sock, ["list-sessions"]) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        monkeypatch.setenv("CARNIVORE_CONTROL_INPUT", "0")
        forked = backend.capture_attach_snapshot(), backend.capture_visible_screen_with_geometry()
        monkeypatch.delenv("CARNIVORE_CONTROL_INPUT")
        started.clear()
        answered = backend.capture_attach_snapshot(), backend.capture_visible_screen_with_geometry()
        assert started == []
        assert answered == forked and "café 日".encode() in answered[0][1]
        backend.resize(70, 15)
        assert started == ["spawn tmux resize-window", "spawn tmux refresh-client"]
        assert backend.capture_visible_screen_with_geometry()[1] == (70, 15)
    finally:
        close_readers()
        subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True, check=False)


def test_only_single_commands_that_start_no_server_skip_the_fork() -> None:
    assert never_starts_server(["resize-window", "-t", "=s:", "-x", "80"])
    assert never_starts_server(["refresh-client", "-S"])
    assert not never_starts_server(["new-session", "-d"])
    assert not never_starts_server(["resize-window", "-t", "=s:", ";", "new-session", "-d"])
    assert not never_starts_server([])


@macos_spawn
def test_keychain_read_is_spawned_by_absolute_path(started, tmp_path, monkeypatch) -> None:
    (tmp_path / "security").write_text("#!/bin/sh\nexit 44\n")
    (tmp_path / "security").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    assert keychain.read_item("engine-cpu-stand-in").state == "absent"
    assert started == ["spawn security"]


def _item(n: int) -> CatalogItem:
    version = ItemVersion(v="1.0.0", src=SourceRef(repo="a/b", path="p", commit="a" * 40), digest="d" * 64, size=1, files=1,
                          scripts=0, published_at="2026-11-25T00:00:00Z",
                          sig=SignatureBlock(key_id="K1", sig="s", tc="", gsig="g"), manifest_schema=2)
    return CatalogItem(id=f"acme/i{n}", kind="skill", publisher="acme", name=f"i{n}", latest="1.0.0",
                       card=ItemCard(title="t", brief="b", tags=["x"]), fm=ItemFrontMatter(description="d"), versions=[version])


def test_listing_reads_revocations_once_off_the_loop_and_sees_a_new_one_at_once(tmp_path) -> None:
    ensure_db_migrated(tmp_path, 4, "0.8.2")
    reader = SimpleNamespace(state_dir=lambda: str(tmp_path))
    now = datetime(2026, 11, 25, tzinfo=timezone.utc)
    services = build_catalog_services(
        index_url=lambda: "https://invalid.invalid/i", api_base_url=lambda: "https://invalid.invalid",
        clock=SimpleNamespace(now=lambda: now, monotonic=time.monotonic), trust_root=production_trust_root(),
        open_db=composition._live_db_factory(reader), read_db=composition._live_read_factory(reader))
    cache = services.index_cache
    key_id = cache.index_key_id
    verified = VerifiedIndex(serial=2, generated_at=now, degraded=False, items=tuple(_item(n) for n in range(5)),
                             untrusted_items=(), refused=(), revocations=(), index_key_id=key_id)
    held = IndexSnapshot(verified=verified, refusal=None, as_of=now, degraded=False, fetched_at=1.0, stale=False)
    cache.snapshot = lambda: held
    threads: List[int] = []
    real = cache._floor_and_revocations

    def counted() -> Any:
        threads.append(threading.get_ident())
        return real()

    cache._floor_and_revocations = counted
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(services=SimpleNamespace(catalog=services))))

    async def listing() -> Dict[str, bool]:
        threads.clear()
        out = await catalog_routes.list_catalog_items(request)
        assert len(threads) == 1 and threads[0] != threading.get_ident()
        return {item.id: item.revoked for item in out.items}

    async def run() -> None:
        assert not any((await listing()).values())
        with closing(connect(db_path_for(tmp_path))) as conn:
            RevocationStore(conn).remember(key_id, [RevocationRef(kind="version", subject="acme/i3@1.0.0",
                                                                  since="2026-11-25T00:00:00Z")])
        assert await listing() == {f"acme/i{n}": n == 3 for n in range(5)}

    asyncio.run(run())
    with closing(composition._live_read_factory(reader)()) as first, closing(composition._live_read_factory(reader)()) as second:
        assert first.execute("SELECT 1").fetchone()[0] == second.execute("SELECT 1").fetchone()[0] == 1
    (tmp_path / "carnivore.db").unlink()
    with pytest.raises(Exception, match="carnivore.db"):
        composition._live_read_factory(reader)()


def test_stats_trim_keeps_every_section_in_whole_hours_and_encodes_the_payload_once(monkeypatch) -> None:
    hour = 1_795_860_000
    payload = {
        "conv_meta": {f"c-{i:05d}": ["acct", "primary"] for i in range(2000)},
        "usage_5m": [[f"c-{n}", hour + h * 3600 + m * 300, "claude", "session", "m", "p" * 24, "a", "p",
                      1, 1, 1, 1, 1, 1, 1, None] for h in range(10) for m in range(12) for n in range(4)],
        "activity": [["c", hour - h * 3600, 3600, "claude", "session", "m", "p" * 24, 1, 1, 1, 1, 1, 1, 1, 1]
                     for h in range(600)],
        "quota": [[hour - h * 3600, 3600, "claude", "a", "five_hour", 40.0, hour, "ok", 0] for h in range(700)],
        "conversations": [[f"v-{i}", "p" * 24, "m", "claude", "session", "a", "u", None, hour, hour, 9, 9, 1, None]
                          for i in range(500)],
        "events": [[f"e-{i}", hour - i, "kind", "subject", "{}" * 20] for i in range(200)],
        "coverage": {"earliest_ts": hour, "latest_ts": hour},
        "mcp": [[hour + i * 3600, "carnivore", f"t{i}", 1, 0, 1] for i in range(600)],
    }
    whole: List[int] = []
    real = v2_export._canonical_size

    def counting(value: Dict[str, Any]) -> int:
        if value.get("usage_5m"):
            whole.append(1)
        return real(value)

    monkeypatch.setattr(v2_export, "_canonical_size", counting)
    cap = 60_000
    out = v2_export._bound_payload(payload, max_bytes=cap)
    assert not whole and real(out) <= cap and out["coverage"] == payload["coverage"]
    for key in ("conv_meta", "usage_5m", "activity", "quota", "conversations", "events", "mcp"):
        assert out[key], key
    per_hour: Dict[int, int] = {}
    for row in out["usage_5m"]:
        per_hour[(row[1] - hour) // 3600] = per_hour.get((row[1] - hour) // 3600, 0) + 1
    assert set(per_hour.values()) == {48} and sorted(per_hour) == list(range(10 - len(per_hour), 10))
    assert out["mcp"] == payload["mcp"][-len(out["mcp"]):]
    assert out["conversations"] == payload["conversations"][:len(out["conversations"])]
    assert list(out["conv_meta"]) == list(payload["conv_meta"])[:len(out["conv_meta"])]
