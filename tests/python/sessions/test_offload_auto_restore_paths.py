
from __future__ import annotations

import asyncio
import subprocess
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core import session_restart
from src.core.backup_health import offload_autorestore
from src.core.session_ops import restart as restart_ops
from src.core.session_recreate_presence import TMUX_PRESENT, TmuxPresence
from src.plugins.sdk import offload_restore, ports
from tests.helpers.bridge_launch import capture_commands, tmux
from tests.python.sessions.test_offload_auto_restore import FakePort
from tests.python.sessions.test_offloaded_guard import offload, plugin, rig  # noqa: F401
from tests.python.sessions.test_wake_start_fresh import _asleep_row, _manager


@pytest.mark.asyncio
async def test_a_recreate_into_a_relay_profile_never_restores_elsewhere_and_never_starts_fresh(rig, monkeypatch, tmux_test_socket, tmp_path) -> None:  # noqa: F811
    from src.api.recreate_action import recreate_by_uuid

    session_uuid, _name, _row_id = _asleep_row(rig, tmux_test_socket)
    offload(rig)
    plugin(True)
    profile = tmp_path / "relay-profile"
    (profile / "projects").mkdir(parents=True)
    port = FakePort(rig, offload_restore.OffloadRestoreResult(True, "written"))
    ports.register(offload_restore.PORT, port)
    capture_commands(monkeypatch, run_instead="sh -c 'sleep 45'")
    try:
        answer = await recreate_by_uuid(session_uuid, "cld", get_manager=_manager, extra_env={"CLAUDE_CONFIG_DIR": str(profile)}, fresh_if_transcript_absent=True)
        try:
            live = tmux(tmux_test_socket, "list-sessions", "-F", "#{session_name}").split()
        except subprocess.CalledProcessError:
            live = []
    finally:
        ports.unregister(offload_restore.PORT)
    assert answer.status == "refused" and answer.code == "offloaded", answer
    assert port.calls == [] and not [n for n in live if n.startswith("carnivore_wf")], "nothing restored, no session started"


@pytest.mark.asyncio
async def test_a_recreate_a_gate_refuses_never_restores(rig, monkeypatch, tmux_test_socket) -> None:  # noqa: F811
    from fastapi import HTTPException

    from src.api.recreate_action import recreate_by_uuid

    session_uuid, _name, _row_id = _asleep_row(rig, tmux_test_socket)
    offload(rig)
    plugin(True)
    port = FakePort(rig, offload_restore.OffloadRestoreResult(True, "written"))
    ports.register(offload_restore.PORT, port)
    try:
        try:
            answer = await recreate_by_uuid(session_uuid, "no-such-wrapper", get_manager=_manager)
            assert answer.status == "refused"
        except HTTPException:
            pass
    finally:
        ports.unregister(offload_restore.PORT)
    assert port.calls == []


@pytest.mark.asyncio
async def test_a_husk_wake_retries_once_after_the_restore_and_no_more(monkeypatch) -> None:
    from src.api import session_attach_routes, session_wake_in_place as wake
    from src.core import restart_live_gate
    from src.core.session_respawn import RESPAWN_OFFLOADED

    answers: List[Any] = [{"kind": RESPAWN_OFFLOADED, "detail": "offloaded"}, {"ok": True, "kind": "agent", "session_id": "ses_x", "conversation": "c"}]
    calls: List[int] = []

    async def respawn(*_a: Any, **_k: Any) -> dict:
        calls.append(1)
        return answers[min(len(calls), 2) - 1]

    restored: List[str] = []

    async def restore(conversation_id: Any) -> offload_autorestore.AutoRestore:
        restored.append(conversation_id)
        return offload_autorestore.AutoRestore(True, True)

    monkeypatch.setattr(session_attach_routes, "respawn_or_http", respawn)
    monkeypatch.setattr(restart_live_gate, "probe_line", lambda *_a: "")
    monkeypatch.setattr(wake, "classify_husk", lambda *_a: wake.HUSK_DEAD)
    monkeypatch.setattr(offload_autorestore, "restore", restore)
    row = {"session_uuid": "u-1", "tmux_name": "carnivore_husk", "tmux_socket": "x", "tmux_created_epoch": 1, "claude_session_uuid": "conv-1", "working_dir": "/tmp"}
    state = SimpleNamespace(session_manager=None)
    done = await wake.wake_dead_pane(state, row, TmuxPresence(TMUX_PRESENT), agent_type=None)
    assert done.status == "started" and calls == [1, 1] and restored == ["conv-1"]
    calls.clear()
    answers[1] = {"kind": RESPAWN_OFFLOADED, "detail": "offloaded"}
    again = await wake.wake_dead_pane(state, row, TmuxPresence(TMUX_PRESENT), agent_type=None)
    assert again.status == "refused" and again.code == "offloaded" and calls == [1, 1], "one retry, then the refusal"


def _restart_rig(tmp_path, monkeypatch, outcomes: List[str]):
    (tmp_path / "carnivore.db").write_bytes(b"")
    monkeypatch.setattr(type(restart_ops.settings), "get_state_dir", lambda self: tmp_path)
    resolved: List[int] = []

    def resolve(conn: Any, session_uuid: str, **kw: Any) -> session_restart.RestartSource:
        resolved.append(1)
        return session_restart.RestartSource(outcomes[min(len(resolved), len(outcomes)) - 1], parent_id=26, working_dir="/tmp", agent_type="claude",
                                            title="S", claude_session_uuid="conv-1", offloaded=True)

    monkeypatch.setattr(session_restart, "resolve_restart_source", resolve)
    monkeypatch.setattr(restart_ops.restart_live_gate, "bound_instance_running", lambda *a: False)
    calls: List[dict] = []

    async def no_account(config_path, *, session_uuid, family):
        return SimpleNamespace(account_id=None)

    async def create(**kwargs: Any) -> None:
        calls.append(kwargs)
        raise RuntimeError("stop after the spawn decision")

    monkeypatch.setattr(restart_ops.restart_account, "resolve", no_account)
    monkeypatch.setattr(restart_ops.restart_account, "family_of", lambda agent_type: "claude")
    monkeypatch.setattr(restart_ops.restart_seam, "check_relaunch", lambda *a: None)
    return calls, SimpleNamespace(session_manager=SimpleNamespace(create_session=create)), resolved


def test_a_restart_restores_once_and_spawns_into_the_restored_conversation(monkeypatch, tmp_path) -> None:
    calls, state, resolved = _restart_rig(tmp_path, monkeypatch, [session_restart.RESTART_CONVERSATION_MISSING, session_restart.RESTART_RESUMABLE])
    restored: List[Any] = []

    async def restore(conversation_id: Any) -> offload_autorestore.AutoRestore:
        restored.append(conversation_id)
        return offload_autorestore.AutoRestore(True, True)

    monkeypatch.setattr(offload_autorestore, "restore", restore)
    with pytest.raises(restart_ops.ReplacementCreateFailed):
        asyncio.run(restart_ops.restart_stopped_session(state, "row-26"))
    assert restored == ["conv-1"] and len(resolved) == 2 and len(calls) == 1


def test_a_restart_that_is_still_missing_after_a_restore_refuses_offloaded_without_looping(monkeypatch, tmp_path) -> None:
    from src.core.backup_health import offload_guard

    calls, state, resolved = _restart_rig(tmp_path, monkeypatch, [session_restart.RESTART_CONVERSATION_MISSING])
    restored: List[Any] = []

    async def restore(conversation_id: Any) -> offload_autorestore.AutoRestore:
        restored.append(conversation_id)
        return offload_autorestore.AutoRestore(True, True)

    info = SimpleNamespace(detail="offloaded", conversation_id="conv-1", sessions=[], bytes=1, plugin_on=True, offloaded_at=None)
    monkeypatch.setattr(offload_autorestore, "restore", restore)
    monkeypatch.setattr(offload_guard, "lookup", lambda _c: info)
    with pytest.raises(restart_ops.ConversationOffloaded):
        asyncio.run(restart_ops.restart_stopped_session(state, "row-26"))
    assert restored == ["conv-1"] and len(resolved) == 2 and calls == []
