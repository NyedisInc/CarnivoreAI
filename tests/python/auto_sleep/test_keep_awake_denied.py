
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_kad_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_kad_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.core.auto_sleep.mac_awake import REFUSED_REASON, MacAwakeGuard

INHIBIT = """#!/bin/sh
for a in "$@"; do case "$a" in --what=*) what="${a#--what=}";; esac; done
case ",$DENY," in *",$what,"*) echo "Failed to inhibit: Access denied" >&2; exit 1;; esac
exec sleep 30
"""
DEAD = "#!/bin/sh\nexit 0\n"


def _tool(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def _guard(path: str) -> MacAwakeGuard:
    return MacAwakeGuard(server_pid=os.getpid(), caffeinate_path=path, settle_seconds=2.0)


def test_sleep_lock_allowed_is_held(tmp_path, monkeypatch):
    monkeypatch.setenv("DENY", "")
    guard = _guard(_tool(tmp_path, "systemd-inhibit", INHIBIT))
    guard.reconcile(1)
    assert guard.status() == ("held", None) and guard.sleep_blocked
    guard.reconcile(0)
    assert guard.status() == ("off", None) and not guard.active


def test_sleep_denied_falls_back_to_idle_and_says_why(tmp_path, monkeypatch):
    monkeypatch.setenv("DENY", "idle:sleep,sleep")
    guard = _guard(_tool(tmp_path, "systemd-inhibit", INHIBIT))
    guard.reconcile(1)
    try:
        assert guard.status() == ("partial", REFUSED_REASON)
        assert guard.active and not guard.sleep_blocked
    finally:
        guard.reconcile(0)


def test_everything_denied_is_unavailable_never_held(tmp_path, monkeypatch):
    monkeypatch.setenv("DENY", "idle:sleep,idle")
    guard = _guard(_tool(tmp_path, "systemd-inhibit", INHIBIT))
    guard.reconcile(1)
    state, reason = guard.status()
    assert state == "unavailable" and reason and not guard.active


def test_an_inhibitor_that_exits_at_once_is_not_held(tmp_path):
    for name in ("systemd-inhibit", "caffeinate"):
        guard = _guard(_tool(tmp_path, name, DEAD))
        guard.reconcile(1)
        state, reason = guard.status()
        assert state == "unavailable" and "exited with code 0" in reason and not guard.active


def test_a_held_child_that_dies_later_is_reported_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("DENY", "")
    guard = _guard(_tool(tmp_path, "systemd-inhibit", INHIBIT))
    guard.reconcile(1)
    guard._proc.kill()  # type: ignore[union-attr]
    guard._proc.wait(timeout=5)  # type: ignore[union-attr]
    assert guard.status()[0] == "unavailable"


def test_caffeinate_path_is_one_attempt_with_unchanged_argv(tmp_path):
    calls = []

    def launcher(args):
        calls.append(args)
        return subprocess.Popen(["sleep", "30"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    path = _tool(tmp_path, "caffeinate", DEAD)
    guard = MacAwakeGuard(server_pid=77, launcher=launcher, caffeinate_path=path, settle_seconds=0.1)
    guard.reconcile(1)
    try:
        assert calls == [[path, "-i", "-w", "77"]] and guard.status() == ("held", None)
    finally:
        guard.reconcile(0)


def test_the_route_reports_state_and_reason(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from src.api import auto_sleep_routes as routes

    monkeypatch.setenv("DENY", "idle:sleep")
    guard = _guard(_tool(tmp_path, "systemd-inhibit", INHIBIT))
    guard.reconcile(1)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(mac_awake_guard=guard)))
    try:
        assert routes._mac_status(request) == ("partial", REFUSED_REASON)
    finally:
        guard.reconcile(0)
