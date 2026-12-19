
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.core.backup_health import offloaded_marker
from src.plugins.sdk import offload_restore, ports
from tests.helpers.bridge_launch import UUID, capture_commands, tmux
from tests.python.sessions.test_offloaded_guard import offload, plugin, rig  # noqa: F401
from tests.python.sessions.test_wake_start_fresh import _asleep_row, _manager, _row, slugify_project_dir


class FakePort:

    def __init__(self, rig, outcome: offload_restore.OffloadRestoreResult) -> None:  # noqa: F811
        self.rig, self.outcome, self.calls = rig, outcome, []

    def restore_conversation(self, conversation_id: str) -> offload_restore.OffloadRestoreResult:
        self.calls.append(conversation_id)
        if self.outcome.ok:
            folder = self.rig.corpus / slugify_project_dir(str(self.rig.work))
            folder.mkdir(exist_ok=True)
            (folder / f"{conversation_id}.jsonl").write_text("{}\n")
            offloaded_marker.write(self.rig.state, [])
        return self.outcome


def _kill_test_sessions(socket: str) -> None:
    for line in tmux(socket, "list-sessions", "-F", "#{session_name}").split():
        if line.startswith("carnivore_wf"):
            tmux(socket, "kill-session", "-t", f"={line}")


@pytest.mark.asyncio
async def test_waking_an_offloaded_session_restores_it_then_resumes_that_conversation(rig, monkeypatch, tmux_test_socket) -> None:  # noqa: F811
    from src.api.session_sleep_routes import wake_by_uuid

    session_uuid, name, row_id = _asleep_row(rig, tmux_test_socket)
    offload(rig)
    plugin(True)
    port = FakePort(rig, offload_restore.OffloadRestoreResult(True, "written"))
    ports.register(offload_restore.PORT, port)
    seen = capture_commands(monkeypatch, run_instead="sh -c 'sleep 45'")
    try:
        answer = await wake_by_uuid(SimpleNamespace(session_manager=_manager()), session_uuid, "cld")
        live = tmux(tmux_test_socket, "list-sessions", "-F", "#{session_name}").split()
    finally:
        ports.unregister(offload_restore.PORT)
        _kill_test_sessions(tmux_test_socket)
    assert answer.status == "started", answer.detail
    assert port.calls == [UUID]
    assert (rig.corpus / slugify_project_dir(str(rig.work)) / f"{UUID}.jsonl").is_file()
    assert seen and all(UUID in cmd for _a, cmd in seen), "the wake resumes the restored conversation"
    assert name in live and _row(rig, session_uuid) == (row_id, name, UUID)


@pytest.mark.parametrize("outcome", [
    offload_restore.OffloadRestoreResult(False, "conflict", "a different file is already at /x/y.jsonl"),
    offload_restore.OffloadRestoreResult(False, "unavailable", "vault_unavailable: not mounted"),
])
@pytest.mark.asyncio
async def test_a_failed_restore_keeps_the_offloaded_refusal_with_its_reason_and_starts_nothing(rig, monkeypatch, tmux_test_socket, outcome) -> None:  # noqa: F811
    from src.api.session_sleep_routes import wake_by_uuid

    session_uuid, name, row_id = _asleep_row(rig, tmux_test_socket)
    offload(rig)
    plugin(True)
    ports.register(offload_restore.PORT, FakePort(rig, outcome))
    capture_commands(monkeypatch, run_instead="sh -c 'sleep 45'")
    state = SimpleNamespace(session_manager=_manager())
    try:
        plain = await wake_by_uuid(state, session_uuid, "cld")
        fresh = await wake_by_uuid(state, session_uuid, "cld", start_fresh=True)
    finally:
        ports.unregister(offload_restore.PORT)
    for answer in (plain, fresh):
        assert answer.status == "refused" and answer.code == "offloaded", answer
    assert outcome.detail in plain.detail
    assert _row(rig, session_uuid) == (row_id, name, UUID)
