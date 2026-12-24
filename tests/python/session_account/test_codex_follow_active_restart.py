
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_cfa_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_cfa_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import recreate_action, recreate_routes
from src.api.auth import require_auth
from src.config import settings
from src.config.provider_accounts import ProviderAccount
from src.core.account_switch import codex_migrate, launch_env, session_pin, store
from src.core.attention import codex_gather, codex_pane_home as cph
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.db_models import SESSION_ORIGIN_OBSERVED
from src.core.provider_ledger import accounts_store
from src.core.session_identity import record_instance
from src.core.session_ops import row_probe
from src.core.session_recreate_presence import TMUX_GONE, TmuxPresence
from tests.s7_helpers import migrated_connection
from tests.socket_guard import derive_test_socket

LOGIN = {"tokens": {"access_token": "synthetic-access-token"}}
TID = "01a26c94-5d77-7c81-93e0-a5e7ee6aa2bb"
PAYLOAD = '{"type":"session_meta","payload":{"id":"01a26c94-5d77-7c81-93e0-a5e7ee6aa2bb"}}\n'


def _tmux(socket: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["tmux", "-L", socket, *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def _pane_dead(socket: str, name: str) -> str:
    proc = _tmux(socket, "list-panes", "-t", name, "-F", "#{pane_dead}")
    return proc.stdout.strip() if proc.returncode == 0 else "?"


def _wait_for(socket: str, name: str, want: str, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _pane_dead(socket, name) == want:
            return True
        time.sleep(0.1)
    return False


def _setup_two_codex_accounts(tmp_path: Path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "agents": {
            "wrappers": [
                {"id": "codex", "family": "codex", "label": "Codex", "script": "sleep 30"}
            ]
        }
    }))
    monkeypatch.setattr(settings, "auth_config_file", str(config))
    default_home = tmp_path / ".codex"
    default_home.mkdir()
    old_home = tmp_path / "old-codex"
    active_home = tmp_path / "active-codex"
    for h in (old_home, active_home):
        h.mkdir()
        (h / "auth.json").write_text(json.dumps(LOGIN))
    accounts_store.upsert_account(
        config, ProviderAccount(id="old-codex", name="Old Codex", provider="codex", codex_home=str(old_home))
    )
    accounts_store.upsert_account(
        config, ProviderAccount(id="active-codex", name="Active Codex", provider="codex", codex_home=str(active_home))
    )
    store.set_active(config, "codex", "active-codex")
    monkeypatch.setattr(launch_env, "_config_path", lambda: config)
    monkeypatch.setattr(codex_gather, "DEFAULT_CODEX_HOME", str(default_home))
    monkeypatch.setattr(cph, "DEFAULT_CODEX_HOME", str(default_home))
    cph.clear_cache()

    rollout = old_home / "sessions" / "2026" / "12" / "11" / f"rollout-2026-12-11T00-00-00-{TID}.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text(PAYLOAD)
    return config, old_home, active_home, rollout


def _manager():
    from src.core.session_manager import SessionManager

    with patch.object(SessionManager, "_load_session_metadata", return_value=None):
        return SessionManager()


@pytest.fixture()
def tmux_socket(request):
    if shutil.which("tmux") is None:
        pytest.skip("real tmux binary not available")
    name = derive_test_socket(f"cfa_{request.node.name[:18]}")
    _tmux(name, "new-session", "-d", "-s", "keeper", "-x", "80", "-y", "24")
    _tmux(name, "set-option", "-wg", "remain-on-exit", "on")
    yield name
    subprocess.run(["tmux", "-L", name, "kill-server"], capture_output=True, check=False)


@pytest.mark.asyncio
async def test_respawn_session_follows_active_codex_and_migrates_rollout(tmux_socket, tmp_path, monkeypatch):
    config, old_home, active_home, src_rollout = _setup_two_codex_accounts(tmp_path, monkeypatch)
    db_dir = tmp_path / "state"
    db_dir.mkdir()
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: db_dir)

    name = "codex_follow_active"
    _tmux(tmux_socket, "new-session", "-d", "-s", name, "-c", str(tmp_path), "-x", "80", "-y", "24", "sh -c 'exit 0'")
    _tmux(tmux_socket, "set-environment", "-t", name, "CODEX_HOME", str(old_home))
    assert _wait_for(tmux_socket, name, "1")
    epoch = int(_tmux(tmux_socket, "display-message", "-p", "-t", name, "#{session_created}").stdout.strip())

    with closing(migrated_connection(db_dir)) as conn:
        record_instance(
            conn,
            socket=tmux_socket,
            name=name,
            epoch=epoch,
            working_dir=str(tmp_path),
            origin=SESSION_ORIGIN_OBSERVED,
            agent_type="codex",
            claude_session_uuid=TID,
        )
        conn.commit()

    mgr = _manager()
    monkeypatch.setattr(
        mgr, "_stored_agent_command_for_tmux_name", lambda *a, **kw: "sh -c 'sleep 30'", raising=False
    )
    result = await mgr.respawn_session(name, socket_name=tmux_socket)
    assert result["ok"] is True, result
    assert _wait_for(tmux_socket, name, "0")

    env_out = _tmux(tmux_socket, "show-environment", "-t", name, "CODEX_HOME").stdout.strip()
    assert env_out == f"CODEX_HOME={active_home}"

    dst_rollout = active_home / "sessions" / "2026" / "12" / "11" / src_rollout.name
    archived = old_home / codex_migrate.MIGRATED_ARCHIVE_DIR / "2026" / "12" / "11" / src_rollout.name
    assert dst_rollout.is_file() and dst_rollout.read_text() == PAYLOAD
    assert not src_rollout.exists()
    assert archived.is_file() and archived.read_text() == PAYLOAD


@pytest.mark.asyncio
async def test_respawn_session_respects_explicit_codex_pin_over_active_codex(tmux_socket, tmp_path, monkeypatch):
    config, old_home, active_home, src_rollout = _setup_two_codex_accounts(tmp_path, monkeypatch)
    db_dir = tmp_path / "state"
    db_dir.mkdir()
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: db_dir)

    name = "codex_pinned_stays"
    _tmux(tmux_socket, "new-session", "-d", "-s", name, "-c", str(tmp_path), "-x", "80", "-y", "24", "sh -c 'exit 0'")
    _tmux(tmux_socket, "set-environment", "-t", name, "CODEX_HOME", str(old_home))
    assert _wait_for(tmux_socket, name, "1")
    epoch = int(_tmux(tmux_socket, "display-message", "-p", "-t", name, "#{session_created}").stdout.strip())

    with closing(migrated_connection(db_dir)) as conn:
        rec = record_instance(
            conn,
            socket=tmux_socket,
            name=name,
            epoch=epoch,
            working_dir=str(tmp_path),
            origin=SESSION_ORIGIN_OBSERVED,
            agent_type="codex",
            claude_session_uuid=TID,
        )
        conn.commit()
    session_pin.apply_choice(config, rec.session_uuid, "old-codex", pinned=True)

    mgr = _manager()
    monkeypatch.setattr(
        mgr, "_stored_agent_command_for_tmux_name", lambda *a, **kw: "sh -c 'sleep 30'", raising=False
    )
    result = await mgr.respawn_session(name, socket_name=tmux_socket)
    assert result["ok"] is True, result
    assert _wait_for(tmux_socket, name, "0")

    env_out = _tmux(tmux_socket, "show-environment", "-t", name, "CODEX_HOME").stdout.strip()
    assert env_out == f"CODEX_HOME={old_home}"
    assert src_rollout.is_file()
    assert not (active_home / "sessions" / "2026" / "12" / "11" / src_rollout.name).exists()


def _recreate_client(tmp_path: Path, monkeypatch, *, row_uuid: str, name: str, old_home: Path, fake_mgr):
    from tests.socket_guard import TEST_SOCKET_NAME

    state_dir = tmp_path / "state"
    state_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: state_dir, raising=True)
    monkeypatch.setattr(row_probe, "socket_name", lambda: TEST_SOCKET_NAME, raising=True)
    monkeypatch.setattr("src.core.restart_live_gate.probe_line", lambda n, s: None, raising=True)
    monkeypatch.setattr(
        row_probe, "measure_presence", lambda n, s: TmuxPresence(outcome=TMUX_GONE, detail="gone"), raising=True
    )
    assert ensure_db_migrated(state_dir).status == "ok"
    with closing(connect(db_path_for(state_dir), create=False)) as conn:
        conn.execute(
            "INSERT INTO sessions (session_uuid, tmux_socket, tmux_name, tmux_created_epoch, working_dir, "
            "origin, agent_type, agent_family, claude_session_uuid, lifecycle, created_at, updated_at) "
            "VALUES (?, ?, ?, 1788821572, ?, 'managed', 'codex', 'codex', ?, 'stopped', "
            "'2026-12-20T00:00:00Z', '2026-12-20T00:00:00Z')",
            (row_uuid, TEST_SOCKET_NAME, name, str(tmp_path), TID),
        )
        conn.commit()

    app = FastAPI()
    app.include_router(recreate_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    app.state.session_manager = fake_mgr
    return TestClient(app)


def test_recreate_action_follows_active_codex_and_migrates_rollout(tmp_path, monkeypatch):
    config, old_home, active_home, src_rollout = _setup_two_codex_accounts(tmp_path, monkeypatch)
    fake_mgr = SimpleNamespace(
        create_session=AsyncMock(return_value=SimpleNamespace(id="ses_new1", tmux_session="codex_recreate_1"))
    )
    client = _recreate_client(
        tmp_path, monkeypatch, row_uuid="row-codex-recreate-1", name="codex_recreate_1", old_home=old_home, fake_mgr=fake_mgr
    )

    resp = client.post("/api/v1/sessions/recreate", json={"session_uuid": "row-codex-recreate-1", "agent_type": "codex"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "started", body.get("detail") or body
    assert fake_mgr.create_session.await_count == 1
    assert fake_mgr.create_session.await_args.kwargs["claude_account"] is None

    dst_rollout = active_home / "sessions" / "2026" / "12" / "11" / src_rollout.name
    archived = old_home / codex_migrate.MIGRATED_ARCHIVE_DIR / "2026" / "12" / "11" / src_rollout.name
    assert dst_rollout.is_file() and dst_rollout.read_text() == PAYLOAD
    assert not src_rollout.exists()
    assert archived.is_file() and archived.read_text() == PAYLOAD


def test_recreate_action_refuses_when_codex_rollout_migration_fails(tmp_path, monkeypatch):
    config, old_home, active_home, src_rollout = _setup_two_codex_accounts(tmp_path, monkeypatch)
    fake_mgr = SimpleNamespace(create_session=AsyncMock())
    client = _recreate_client(
        tmp_path, monkeypatch, row_uuid="row-codex-recreate-2", name="codex_recreate_2", old_home=old_home, fake_mgr=fake_mgr
    )
    monkeypatch.setattr(codex_migrate, "migrate_rollout", lambda *a, **kw: None)

    resp = client.post("/api/v1/sessions/recreate", json={"session_uuid": "row-codex-recreate-2", "agent_type": "codex"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "refused", body.get("detail") or body
    assert "migrate codex thread rollout" in body["detail"], body.get("detail")
    assert fake_mgr.create_session.await_count == 0
    assert src_rollout.is_file()
