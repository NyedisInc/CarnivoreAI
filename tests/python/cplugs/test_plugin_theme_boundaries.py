
from __future__ import annotations

import contextlib
import mimetypes
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional, Sequence

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_ptb_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_ptb_logs_"))
os.environ.setdefault("CLOUDE_USER_THEMES_DIR", tempfile.mkdtemp(prefix="cc_ptb_themes_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

from src import security_headers as sh  # noqa: E402
from src.core.skills.plugin_safe_subset import SCRIPT_EXTENSIONS  # noqa: E402
from src.core.skills.updates import auto_update_eligible  # noqa: E402
from src.plugins.runtime import sandbox  # noqa: E402
from src.plugins.runtime.storage import HostStorage, StorageRefused  # noqa: E402
from tests.test_skill_updates import BODY_SHA, row, version  # noqa: E402

MAC_SANDBOX = pytest.mark.skipif(sys.platform != "darwin" or not os.path.exists("/usr/bin/sandbox-exec"), reason="needs macOS sandbox-exec")


def test_nothing_under_themes_runs_as_a_page_and_every_theme_file_still_loads(tmp_path: Path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.shell.static import NoCacheStaticFiles
    from src.main import SecurityHeadersMiddleware

    theme = tmp_path / "evil"
    theme.mkdir()
    names = ("page.html", "page.svg", "x.ecma", "effects.js", "bg.png", "clip.mp4", "theme.json")
    for name in names:
        (theme / name).write_bytes(b"x")
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)
    app.mount("/themes", NoCacheStaticFiles(directory=str(tmp_path), html=False))
    client = TestClient(app)
    for url in [f"/themes/evil/{name}" for name in names] + ["/themes/evil/page%2Ehtml", "/themes/evil/missing.html"]:
        got = client.get(url)
        assert got.status_code == (404 if "missing" in url else 200), url
        assert got.headers["content-security-policy"] == sh.CONTENT_SECURITY_POLICY_USER_THEME, url
    policy = sh.CONTENT_SECURITY_POLICY_USER_THEME
    assert policy.startswith("sandbox;") and "allow-" not in policy and "frame-ancestors 'none'" in policy
    again = client.get("/themes/evil/page.html", headers={"If-None-Match": client.get("/themes/evil/page.html").headers["etag"]})
    assert again.status_code == 304 and again.headers["content-security-policy"] == policy
    assert "javascript" in client.get("/themes/evil/effects.js").headers["content-type"]
    assert client.get("/themes/evil/clip.mp4").headers["content-type"] == "video/mp4"
    assert sh.csp_for_path("/static/css/themes/claude/theme.json") == sh.CONTENT_SECURITY_POLICY


def test_every_extension_a_browser_runs_as_javascript_counts_as_a_script() -> None:
    mimetypes.init()
    served = {ext for ext, kind in mimetypes.types_map.items() if kind.endswith(("javascript", "ecmascript"))}
    assert served | {".ecma"} <= SCRIPT_EXTENSIONS


def _sandboxed(tmp_path: Path, runtime_cmd: str, filename: str, source: str, *, drop: Sequence[str] = ()) -> "subprocess.CompletedProcess[str]":
    root = Path(os.path.realpath(tmp_path))
    code, data, runtime = root / "code", root / "data", root / "runtime"
    for folder in (code, data / "files", runtime):
        folder.mkdir(parents=True, exist_ok=True)
    (code / filename).write_text(source, encoding="utf-8")
    try:
        rt = sandbox.resolve_runtime([runtime_cmd, filename], code)
    except sandbox.SandboxUnavailable as exc:
        pytest.skip(str(exc))
    layout = sandbox.Layout(interpreter=rt.interpreter, stdlib_root=rt.stdlib_root, runtime_dir=runtime, code_dir=code, data_dir=data,
                            runtime_kind=rt.kind, read_roots=rt.read_roots, exec_paths=rt.exec_paths, allow_fork=rt.allow_fork)
    profile = sandbox.write_profile(layout)
    text = profile.read_text(encoding="utf-8")
    for line in drop:
        assert line in text
        text = text.replace(line, "")
    profile.write_text(text, encoding="utf-8")
    argv = sandbox.build_polyglot_command(layout, profile, [str(rt.primary_exec), str(code / filename)])
    return subprocess.run(argv, capture_output=True, text=True, timeout=60, env=sandbox.allow_env(layout), cwd=str(data / "files"), check=False)


@MAC_SANDBOX
def test_a_sandboxed_plugin_cannot_read_another_process(tmp_path: Path) -> None:
    marker = "PTB_MARKER_3629"
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env={**os.environ, marker: "1"})
    script = (
        "import ctypes,time\n"
        "libc=ctypes.CDLL(None)\n"
        f"mib=(ctypes.c_int*3)(1,49,{victim.pid})\n"
        "size=ctypes.c_size_t(1<<20); buf=ctypes.create_string_buffer(size.value)\n"
        "rc=libc.sysctl(mib,3,buf,ctypes.byref(size),None,0)\n"
        f"print('READ' if rc==0 and b'{marker}' in buf.raw[:size.value] else 'DENIED')\n"
    )
    new_lines = ("(deny process-info*)", '(deny sysctl-read (sysctl-name-prefix "kern.procargs"))')
    try:
        closed = _sandboxed(tmp_path, "python3", "main.py", script)
        control = _sandboxed(tmp_path, "python3", "main.py", script, drop=new_lines)
    finally:
        victim.kill()
        victim.wait(timeout=10)
    assert control.stdout.strip() == "READ", control.stderr[-400:]
    assert closed.stdout.strip() == "DENIED", closed.stderr[-400:]


@MAC_SANDBOX
@pytest.mark.parametrize("runtime_cmd,filename,source", [
    ("python3", "main.py", "import json, asyncio\nprint('ran')\n"),
    ("node", "main.js", "require('fs'); require('os').cpus(); console.log('ran')\n"),
    ("bun", "main.js", "require('os').cpus(); console.log('ran')\n"),
    ("bash", "main.sh", "echo ran\n"),
])
def test_every_plugin_runtime_still_starts(tmp_path: Path, runtime_cmd: str, filename: str, source: str) -> None:
    done = _sandboxed(tmp_path, runtime_cmd, filename, source)
    assert (done.returncode, done.stdout.strip()) == (0, "ran"), done.stderr[-600:]


@MAC_SANDBOX
def test_the_probe_reports_this_computer_usable() -> None:
    result = sandbox.probe()
    assert result.ok, result.detail


def _as_linux(monkeypatch: pytest.MonkeyPatch, euid: int, tools: Sequence[str]) -> None:
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    monkeypatch.setattr(sandbox.os, "geteuid", lambda: euid)
    monkeypatch.setattr(sandbox.shutil, "which", lambda name, *a, **k: f"/usr/bin/{name}" if name in tools else None)


def _layout(tmp_path: Path) -> sandbox.Layout:
    return sandbox.Layout(interpreter=tmp_path / "py", stdlib_root=tmp_path, runtime_dir=tmp_path, code_dir=tmp_path, data_dir=tmp_path)


def test_a_linux_user_without_bubblewrap_is_refused_not_half_sandboxed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _as_linux(monkeypatch, 1000, ("unshare", "setpriv"))
    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    assert sandbox.unshare_prefix() is None
    for attempt in (sandbox.require_backend, lambda: sandbox.build_polyglot_command(_layout(tmp_path), None, ["true"])):
        with pytest.raises(sandbox.SandboxUnavailable, match="install it .sudo apt install bubblewrap"):
            attempt()
    probed = sandbox.probe()
    assert not probed.ok and "bubblewrap" in probed.detail


def test_linux_with_bubblewrap_and_the_root_catalog_gate_still_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _as_linux(monkeypatch, 1000, ("bwrap",))
    sandbox.require_backend()
    assert sandbox.build_polyglot_command(_layout(tmp_path), None, ["true"])[0] == "/usr/bin/bwrap"
    _as_linux(monkeypatch, 0, ("unshare", "setpriv"))
    monkeypatch.setattr(sandbox.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    sandbox.require_backend()
    command = sandbox.build_polyglot_command(_layout(tmp_path), None, ["true"])
    assert command[:3] == ["/usr/bin/unshare", "-n", "/usr/bin/setpriv"] and "65534" in command


@pytest.mark.parametrize("planted", ["host.db", "host.db-journal", "host.db-wal"])
def test_the_host_never_follows_a_link_planted_at_its_plugin_database(tmp_path: Path, planted: str) -> None:
    data, victim = tmp_path / "data", tmp_path / "victim"
    store = HostStorage(data)
    store.put("k", {"n": 1})
    assert store.get("k") == {"n": 1}
    (data / planted).unlink(missing_ok=True)
    (data / planted).symlink_to(victim)
    for attempt in (lambda: store.put("k", 2), lambda: store.get("k"), lambda: HostStorage(data)):
        with pytest.raises(StorageRefused, match="not a regular file"):
            attempt()
    assert not victim.exists()


@pytest.mark.parametrize("kind,updates_itself", [("plugin", False), ("mod", False), ("cplug", False), ("skill", True)])
def test_only_a_plain_skill_kind_updates_itself(kind: str, updates_itself: bool) -> None:
    got = auto_update_eligible(row(kind=kind), version(), BODY_SHA, verified=True, scripts_present=False)
    assert got.ok is updates_itself, got.reason


def test_the_switch_for_a_claude_code_plugin_is_refused_by_the_server() -> None:
    from fastapi import HTTPException
    from src.api.catalog_installed_support import patch_now
    from src.models.catalog_api import InstalledPatchRequest

    current = row(kind="plugin", auto_update=False)

    class _Ledger:
        def get(self, _install_id: str) -> Optional[Any]:
            return current

    catalog = SimpleNamespace(ledger=lambda: contextlib.nullcontext(_Ledger()))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(services=SimpleNamespace(catalog=catalog))))
    with pytest.raises(HTTPException) as refused:
        patch_now(request, "i1", InstalledPatchRequest(auto_update=True, expected_revision=1))
    assert (refused.value.status_code, refused.value.detail["code"]) == (409, "plugin_never_auto_updates")
