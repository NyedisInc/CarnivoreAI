
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from src.core.backup_health import offload_autorestore
from src.core.pack.move import session_move
from src.core.session_respawn import RESPAWN_OFFLOADED
from src.plugins.sdk import offload_restore, ports


class _Port:

    def __init__(self, ok: bool) -> None:
        self.ok, self.calls = ok, []

    def restore_conversation(self, conversation_id: str) -> offload_restore.OffloadRestoreResult:
        self.calls.append(conversation_id)
        return offload_restore.OffloadRestoreResult(self.ok, "written" if self.ok else "unavailable", "" if self.ok else "vault unmounted")


@pytest.fixture
def lookup_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.backup_health import offload_guard

    monkeypatch.setattr(offload_guard, "lookup", lambda cid: SimpleNamespace(conversation_id=cid, unreadable=False) if cid else None)


@pytest.mark.asyncio
async def test_the_respawn_route_restores_an_offloaded_husk_then_respawns_once(monkeypatch: pytest.MonkeyPatch, lookup_hits: None) -> None:
    from src.api import session_attach_routes as routes
    from src.models import RespawnSessionRequest

    answers: List[Dict[str, Any]] = [{"kind": RESPAWN_OFFLOADED, "ok": False, "detail": "offloaded", "session_uuid": "row-1"},
                                     {"kind": "agent", "ok": True, "detail": "", "session_uuid": "row-1", "name": "n", "conversation": "resumed"}]

    async def respawn(*_a: Any, **_k: Any) -> Dict[str, Any]:
        return answers.pop(0)

    async def nothing(*_a: Any, **_k: Any) -> bool:
        return True

    monkeypatch.setattr(routes, "respawn_or_http", respawn)
    monkeypatch.setattr(routes, "nothing_running", nothing)
    monkeypatch.setattr(routes.row_probe, "read_row", lambda _u: {"row": {"claude_session_uuid": "conv-1"}, "row_read_ok": True})
    port = _Port(True)
    ports.register(offload_restore.PORT, port)
    try:
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_manager=object())))
        out = await routes.respawn_session(request, RespawnSessionRequest(session_name="carnivore_x"))
    finally:
        ports.unregister(offload_restore.PORT)
    assert port.calls == ["conv-1"] and out.ok and not answers


@pytest.mark.asyncio
async def test_a_failed_restore_keeps_the_offloaded_refusal_with_its_reason_and_never_retries(lookup_hits: None) -> None:
    calls: List[int] = []

    async def respawn() -> Dict[str, Any]:
        calls.append(1)
        return {"kind": RESPAWN_OFFLOADED, "ok": False, "detail": "offloaded"}

    async def conversation_of(_r: Dict[str, Any]) -> str:
        return "conv-1"

    ports.register(offload_restore.PORT, _Port(False))
    try:
        result, auto = await offload_autorestore.respawn_restoring(respawn, conversation_of)
    finally:
        ports.unregister(offload_restore.PORT)
    assert len(calls) == 1 and result["kind"] == RESPAWN_OFFLOADED and "vault unmounted" in auto.refusal_detail("offloaded")


def test_a_pack_move_of_an_offloaded_session_says_offloaded(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    from src.core.backup_health import offload_guard
    from src.core.pack.migrate import transcripts

    monkeypatch.setattr(transcripts, "source_files", lambda *_a, **_k: [])
    monkeypatch.setattr(offload_guard, "lookup", lambda cid: SimpleNamespace(conversation_id=cid, unreadable=False))
    with pytest.raises(session_move.MigrateError) as caught:
        session_move.conversation_files(str(tmp_path), "conv-1")
    assert caught.value.code == "offloaded"
    monkeypatch.setattr(offload_guard, "lookup", lambda cid: None)
    with pytest.raises(session_move.MigrateError) as caught:
        session_move.conversation_files(str(tmp_path), "conv-1")
    assert caught.value.code == "no_conversation_file"


def test_core_reports_the_sleeping_sessions_an_automation_will_wake_and_refuses_the_loop_thread() -> None:
    import asyncio
    import threading

    from src.core.backup_health.wake_scheduled import WakeScheduledPort

    def automation(uuid: str, mode: str) -> Dict[str, Any]:
        return {"enabled": True, "next_fire_at": 99.0, "target": {"kind": "session_message", "session_uuid": uuid, "if_asleep": mode}}

    store = SimpleNamespace(list_all=lambda: [automation("u1", "wake"), automation("u2", "skip")])
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        port = WakeScheduledPort(SimpleNamespace(automation_store=store), loop)
        assert port.scheduled([("u1", 1), ("u2", 1), ("u3", 1)]) == frozenset({"u1"})

        async def on_loop() -> None:
            port.scheduled([("u1", 1)])

        with pytest.raises(RuntimeError):
            asyncio.run_coroutine_threadsafe(on_loop(), loop).result(timeout=5)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        loop.close()
