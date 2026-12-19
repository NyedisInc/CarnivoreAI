
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.core.swarm import body, delivery, project_removal, spawn, store
from src.core.swarm.cards import capacity


def test_h12_spawn_enforces_card_grants(monkeypatch):
    async def fake_gate_inputs(project_id):
        return ({"project_id": project_id, "project_grant": 0}, False)

    async def fake_run_db(fn):
        return fn(None)

    monkeypatch.setattr(capacity, "gate_inputs", fake_gate_inputs)
    monkeypatch.setattr(capacity, "refusal", lambda c, pid, grants, floors=False, profile=None: "project_grant")
    monkeypatch.setattr(capacity, "refusal_text", lambda code, profile=None: f"blocked:{code}")
    monkeypatch.setattr(body, "run_db", fake_run_db)

    with pytest.raises(spawn.SpawnRefused, match="blocked:project_grant"):
        asyncio.run(spawn._check_floors({"project_id": 42}, None, floors_enabled=False, check_grants=True))


def test_h12_admission_lock_is_asyncio_lock_and_serializes_concurrent_checks():
    assert isinstance(spawn.ADMISSION_LOCK, asyncio.Lock)

    async def scenario():
        active = 0
        max_seen = 0
        admitted = 0

        async def worker():
            nonlocal active, max_seen, admitted
            async with spawn.ADMISSION_LOCK:
                active += 1
                max_seen = max(max_seen, active)
                await asyncio.sleep(0.01)
                if admitted < 1:
                    admitted += 1
                active -= 1

        await asyncio.gather(worker(), worker(), worker())
        return max_seen, admitted

    max_seen, admitted = asyncio.run(scenario())
    assert max_seen == 1 and admitted == 1


def test_h12_repeated_lifecycle_refs_are_unique_and_not_swallowed_by_kickoff_dedupe(monkeypatch):
    refs = []

    async def fake_deliver_text(app_state, agent_id, text, *, source, authority, source_ref=None, **kw):
        refs.append(source_ref)
        return "delivered"

    monkeypatch.setattr(delivery, "deliver_text", fake_deliver_text)
    monkeypatch.setattr(body, "run_db", lambda fn: asyncio.sleep(0, result=fn(None)))

    asyncio.run(project_removal.tell_company(SimpleNamespace(), 9, "alpha"))
    asyncio.run(project_removal.tell_company(SimpleNamespace(), 9, "alpha"))
    assert len(refs) == 2
    assert all(r.startswith("project_deleted:alpha:") for r in refs)
    assert refs[0] != refs[1]

    kickoff_calls = []
    monkeypatch.setattr(delivery, "kickoff_recorded", lambda c, aid, ref: kickoff_calls.append(ref) or True)
    monkeypatch.setattr(store, "get_agent", lambda c, aid: {"id": aid, "state": "awake", "torn_down_at": None, "host_key": "local"})
    monkeypatch.setattr(store, "get_open_wake", lambda c, aid: None)
    monkeypatch.setattr(body, "live_info", lambda app_state, agent: asyncio.sleep(0, result=None))

    state_joined, code_joined = asyncio.run(delivery._attempt(
        SimpleNamespace(), 9, "joined", "wake_prompt", "system", "member_joined:9:123", None
    ))
    assert state_joined == "failed" and code_joined == "session_gone"
    assert kickoff_calls == []

    state_wake, code_wake = asyncio.run(delivery._attempt(
        SimpleNamespace(), 9, "kickoff", "wake_prompt", "system", "wake:9:1", None
    ))
    assert state_wake == "delivered" and code_wake is None
    assert kickoff_calls == ["wake:9:1"]


def test_m12_paste_not_settled_not_in_busy_and_queue_drains_strictly_fifo(monkeypatch):
    assert "paste_not_settled" not in delivery._BUSY

    monkeypatch.setattr(body, "run_db", lambda fn: asyncio.sleep(0, result=fn(None)))
    monkeypatch.setattr(store, "get_agent", lambda c, aid: {"id": aid, "state": "awake", "torn_down_at": None, "host_key": "local"})
    monkeypatch.setattr(store, "get_open_wake", lambda c, aid: None)
    fake_info = SimpleNamespace(session=SimpleNamespace(id="ses_9"), startup_gate="ready")
    monkeypatch.setattr(body, "live_info", lambda app_state, agent: asyncio.sleep(0, result=fake_info))
    monkeypatch.setattr(delivery, "record", lambda *a, **k: 1)
    monkeypatch.setattr(delivery, "discard", lambda row: None)
    monkeypatch.setattr(delivery, "_shim", lambda app_state: SimpleNamespace())

    async def fail_paste(req, sid, text, **kw):
        raise HTTPException(status_code=409, detail={"code": "paste_not_settled", "message": "not settled"})

    import src.api.one_shot_routes as one_shot_routes
    monkeypatch.setattr(one_shot_routes, "paste_through_gates", fail_paste)

    st, code = asyncio.run(delivery._attempt(SimpleNamespace(), 9, "hi", "board_say", "agent", "say:1", None))
    assert st == "failed" and code == "paste_not_settled"

    monkeypatch.setattr(delivery, "RETRY_S", 0.01)
    delivered_order = []
    busy = {"on": True}

    async def fake_attempt(app_state, agent_id, text, source, authority, source_ref, owner_message_ref):
        if busy["on"]:
            return "retry", "pane_dialog_open"
        delivered_order.append(text)
        return "delivered", None

    monkeypatch.setattr(delivery, "_attempt", fake_attempt)

    async def run_fifo():
        delivery._queues.clear()
        delivery._pending.clear()
        delivery._drainers.clear()
        for label in ("first", "second", "third"):
            ans = await delivery.deliver_text(SimpleNamespace(), 77, label, source="board_say", authority="agent", window_s=5.0)
            assert ans == "held"
        busy["on"] = False
        for _ in range(50):
            if len(delivered_order) == 3:
                break
            await asyncio.sleep(0.01)
        for t in list(delivery._drainers.values()):
            t.cancel()
        await asyncio.sleep(0)

    asyncio.run(run_fifo())
    assert delivered_order == ["first", "second", "third"]
