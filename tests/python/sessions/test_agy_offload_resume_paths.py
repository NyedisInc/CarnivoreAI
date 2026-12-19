
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from src.config import settings
from src.core.backup_health import offload_guard, offloaded_marker
from src.core.deepsearch import fallback_hook
from src.plugins.sdk import offload_restore, ports
from tests.helpers.bridge_launch import seed_row, tmux, use_bridge_config
from tests.python.sessions.test_wake_start_fresh import _manager

ID = "547ee33e-2605-466d-a37e-10594ff9b4d3"
PATHS = ["wake", "recreate", "restart_stopped", "respawn_dead", "respawn_live", "rotation", "reopen_offer"]
SITUATIONS = {
    "offloaded_restores": (dict(marker=True, port=True), True),
    "offloaded_restore_fails": (dict(marker=True, port=False), False),
    "gone_no_marker": (dict(), False),
    "corrupt_marker": (dict(corrupt=True), False),
    "transcript_but_no_database": (dict(files=dict(db=False)), False),
    "healthy": (dict(files=dict()), True),
    "database_only": (dict(files=dict(brain=False)), True),
}


@pytest.fixture
def rig(tmp_path, monkeypatch, tmux_test_socket):
    home = tmp_path / "ho me"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    use_bridge_config(tmp_path, monkeypatch)
    fake = tmp_path / "bin" / "agyfake"
    fake.parent.mkdir()
    ran = tmp_path / "ran"
    fake.write_text(f"#!/bin/sh\necho \"$@\" >> '{ran}'\nexec sleep 60\n")
    fake.chmod(0o755)
    cfg = Path(settings.auth_config_file)
    data = json.loads(cfg.read_text())
    data.setdefault("launch_profiles", {}).setdefault("profiles", []).append(
        {"id": "agy-main", "harness": "custom", "label": "agy", "shell_profile": False, "custom_command": {"script": 'agyfake "$@"'},
         "agent": {"process": "agy", "rules": "agy", "resume": "agyfake --conversation {id}"}})
    data["launch_profiles"]["approved_resume_prefixes"] = ["agyfake"]
    cfg.write_text(json.dumps(data))
    monkeypatch.setattr(settings, "_auth_config_cache", None)
    work = tmp_path / "work"
    work.mkdir()
    store = home / ".gemini" / "antigravity-cli"
    (store / "brain").mkdir(parents=True)
    from src.core.agy import transcripts

    monkeypatch.setattr(transcripts, "AGY_HOME", store)
    keep = "keep" + uuid.uuid4().hex[:5]
    subprocess.run(["tmux", "-L", tmux_test_socket, "new-session", "-d", "-s", keep, "sleep 300"], check=True, env={**os.environ})
    tmux(tmux_test_socket, "set-environment", "-g", "HOME", str(home))
    tmux(tmux_test_socket, "set-environment", "-g", "PATH", f"{fake.parent}:/usr/bin:/bin")
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")
    fallback_hook.unregister(offload_guard.SAVE_SOURCE_ID)
    fallback_hook.end_boot()
    out = SimpleNamespace(home=home, state=tmp_path / "state", work=work, ran=ran, store=store, name=f"carnivore_wf{uuid.uuid4().hex[:6]}", sock=tmux_test_socket)
    yield out
    for line in tmux(tmux_test_socket, "list-sessions", "-F", "#{session_name}").split():
        if line.startswith("carnivore_wf") or line == keep:
            tmux(tmux_test_socket, "kill-session", "-t", f"={line}")
    settings._auth_config_cache = None


def seed(rig, epoch: int, stopped: bool, source: str = "slept_by_timer") -> str:
    from src.core.db import connect, db_path_for

    u = seed_row(rig.state, rig.sock, rig.name, epoch, **({"lifecycle_source": source} if stopped else {}))
    with closing(connect(db_path_for(rig.state), create=False)) as conn:
        conn.execute("update sessions set agent_type='agy-main', agent_family='custom', claude_session_uuid=?, working_dir=?, launch_record=? where session_uuid=?",
                     (ID, str(rig.work), json.dumps({"profile": "agy-main", "harness": "custom", "v": 1}), u))
        conn.commit()
    return u


def put_files(rig, db: bool = True, brain: bool = True) -> None:
    if db:
        (rig.store / "conversations").mkdir(parents=True, exist_ok=True)
        (rig.store / "conversations" / f"{ID}.db").write_bytes(b"x")
    if brain:
        logs = rig.store / "brain" / ID / ".system_generated" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "transcript.jsonl").write_text("{}\n")


class Port:

    def __init__(self, rig, ok: bool) -> None:
        self.rig, self.ok, self.calls = rig, ok, []

    def restore_conversation(self, conversation_id: str) -> offload_restore.OffloadRestoreResult:
        self.calls.append(conversation_id)
        if self.ok:
            put_files(self.rig)
            offloaded_marker.write(self.rig.state, [])
        return offload_restore.OffloadRestoreResult(self.ok, "written" if self.ok else "failed", "" if self.ok else "vault unmounted")


def arrange(rig, spec: Dict[str, Any]) -> Optional[Port]:
    if spec.get("marker") or spec.get("corrupt"):
        offloaded_marker.write(rig.state, [(ID, ["S1"], 10)])
    if spec.get("corrupt"):
        (rig.state / offloaded_marker.MARKER_FILE).write_text("{broken")
    if "files" in spec:
        put_files(rig, **spec["files"])
    if "port" in spec:
        port = Port(rig, spec["port"])
        ports.register(offload_restore.PORT, port)
        fallback_hook.register(offload_guard.SAVE_SOURCE_ID, SimpleNamespace())
        return port
    return None


def drive(rig, path: str) -> Any:
    if path in ("wake", "recreate"):
        u = seed(rig, 1790000000, True)
        if path == "wake":
            from src.api.session_sleep_routes import wake_by_uuid

            coro = wake_by_uuid(SimpleNamespace(session_manager=_manager()), u, "agy-main")
        else:
            from src.api.recreate_action import recreate_by_uuid

            coro = recreate_by_uuid(u, "agy-main", get_manager=_manager)
    elif path == "restart_stopped":
        from src.core.session_ops.restart import restart_stopped_session

        u = seed(rig, 1790000000, True, source="closed_by_user")
        coro = restart_stopped_session(SimpleNamespace(session_manager=_manager()), u)
    else:
        tmux(rig.sock, "new-session", "-d", "-s", rig.name, "-c", str(rig.work), "sleep 120")
        tmux(rig.sock, "set-option", "-t", rig.name, "remain-on-exit", "on")
        if path in ("respawn_dead", "reopen_offer"):
            tmux(rig.sock, "respawn-pane", "-k", "-t", f"={rig.name}:", "true")
            time.sleep(0.4)
        epoch = int(tmux(rig.sock, "display-message", "-p", "-t", f"={rig.name}:", "#{session_created}").strip())
        u = seed(rig, epoch, False)
        manager = _manager()
        app = SimpleNamespace(state=SimpleNamespace(session_manager=manager))
        if path == "rotation":
            from src.core.account_switch import agy_rotate

            async def rotate() -> Any:
                info = await _info_of(manager, rig)
                return await agy_rotate._restart_one(manager, SimpleNamespace(), info, send_continue=False)

            coro = rotate()
        elif path == "reopen_offer":
            from src.core.notify_caps import effects

            async def reopen() -> Any:
                info = await _info_of(manager, rig)
                return await effects.reopen(app.state, info.session.id)

            coro = reopen()
        else:
            from src.api.session_attach_routes import respawn_session
            from src.models import RespawnSessionRequest

            body = RespawnSessionRequest(session_name=rig.name, confirm_restart_live=(path == "respawn_live"))
            coro = respawn_session(SimpleNamespace(app=app), body)
    try:
        return asyncio.run(asyncio.wait_for(coro, 60))
    except BaseException as exc:  # noqa: BLE001
        return f"RAISED {type(exc).__name__}: {getattr(exc, 'detail', exc)}"


async def _info_of(manager: Any, rig: Any) -> Any:
    from src.models.sessions import Session, SessionInfo

    info = SessionInfo(session=Session(id="ses_1", working_dir=str(rig.work), agent_type="agy-main"), tmux_session=rig.name, label=rig.name,
                       agent_family="custom", agent_type="agy-main", claude_session_uuid=ID)
    assert getattr(info.session, "claude_session_uuid", None) is None

    async def get_session_info(_sid: Any = None) -> Any:
        return info

    manager.get_session_info = get_session_info
    return info


def agy_ran(rig) -> List[str]:
    time.sleep(1.0)
    return rig.ran.read_text().split("\n") if rig.ran.exists() else []


@pytest.mark.parametrize("situation", list(SITUATIONS))
@pytest.mark.parametrize("path", PATHS)
def test_agy_runs_only_on_a_conversation_that_is_on_disk_and_an_offloaded_one_is_restored_first(rig, path, situation):
    spec, may_run = SITUATIONS[situation]
    port = arrange(rig, spec)
    try:
        answer = drive(rig, path)
        ran = agy_ran(rig)
        if may_run:
            assert any(f"--conversation {ID}" in line for line in ran), (answer, ran)
        else:
            assert not ran, (answer, ran)
        if spec.get("port") is True:
            assert port.calls == [ID], (answer, port.calls)
        if spec.get("port") is False:
            assert port.calls and set(port.calls) == {ID} and not ran
    finally:
        if port is not None:
            ports.unregister(offload_restore.PORT)
            fallback_hook.unregister(offload_guard.SAVE_SOURCE_ID)
        for line in tmux(rig.sock, "list-sessions", "-F", "#{session_name}").split():
            if not line.startswith("keep"):
                tmux(rig.sock, "kill-session", "-t", f"={line}")
