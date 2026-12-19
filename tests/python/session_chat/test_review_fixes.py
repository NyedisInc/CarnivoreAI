
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List

from src.core.session_chat import receipts, states
from src.plugins.sessionchat import routes
from tests.python.session_chat.chat_helpers import CONV_A, CONV_B, SESSION, MemoryStore, Transcript, feed_for, submitted_row


def _rig(tmp_path: Path, *transcripts: Transcript):
    store, feed, notified = MemoryStore(), feed_for(*transcripts), []
    return store, feed, receipts.Deps(store=store, feed=feed, notify=notified.append), notified


def _settle(deps: receipts.Deps, store: MemoryStore) -> Dict[str, Dict[str, Any]]:
    asyncio.run(receipts.reconcile(deps, SESSION))
    return {r["id"]: r for r in store.for_session(SESSION)}


def test_a_rewritten_transcript_restarts_the_search_and_stops_notifying(tmp_path: Path) -> None:
    a = Transcript(tmp_path, CONV_A)
    a.human("old")
    a.reply("old answer")
    store, feed, deps, notified = _rig(tmp_path, a)
    bound, waiting = submitted_row(store, feed, "one"), submitted_row(store, feed, "two")
    a.human("one")
    assert _settle(deps, store)[bound["id"]]["state"] == states.DELIVERED
    a.path.write_bytes(b"")
    a.human("fresh start")
    rows = _settle(deps, store)
    assert rows[bound["id"]]["state"] == states.DELIVERED
    assert (rows[waiting["id"]]["state"], rows[waiting["id"]]["after"]) == (states.UNCERTAIN, rows[waiting["id"]]["after"])
    _settle(deps, store)
    notified.clear()
    _settle(deps, store)
    assert notified == []
    a.human("two")
    a.reply("done")
    assert _settle(deps, store)[waiting["id"]]["state"] == states.ANSWERED


def test_a_second_queued_message_is_not_uncertain_while_it_still_waits(tmp_path: Path) -> None:
    a = Transcript(tmp_path, CONV_A)
    a.human("old")
    a.reply("old answer")
    store, feed, deps, _ = _rig(tmp_path, a)
    first, second = submitted_row(store, feed, "r1"), submitted_row(store, feed, "r2")
    a.working_reply("busy")
    a.queue("enqueue", "r1")
    a.queue("enqueue", "r2")
    a.turn_duration()
    a.queue("dequeue")
    a.human("r1")
    a.reply("r1 done")
    rows = _settle(deps, store)
    assert (rows[first["id"]]["state"], rows[second["id"]]["state"]) == (states.ANSWERED, states.HELD_BY_CLAUDE)
    a.queue("dequeue")
    a.human("r2")
    a.reply("r2 done")
    assert _settle(deps, store)[second["id"]]["state"] == states.ANSWERED


def test_a_pulled_back_queue_makes_a_held_row_uncertain(tmp_path: Path) -> None:
    a = Transcript(tmp_path, CONV_A)
    a.human("old")
    a.reply("old answer")
    store, feed, deps, _ = _rig(tmp_path, a)
    row = submitted_row(store, feed, "later")
    a.working_reply("busy")
    a.queue("enqueue", "later")
    a.queue("popAll", "later")
    assert _settle(deps, store)[row["id"]]["state"] == states.UNCERTAIN


def test_a_delivered_row_still_answers_after_a_conversation_switch(tmp_path: Path) -> None:
    a, b = Transcript(tmp_path, CONV_A), Transcript(tmp_path, CONV_B)
    for _ in range(6):
        a.human("padding to push offsets up")
        a.reply("padding answer")
    store, feed, deps, _ = _rig(tmp_path, a, b)
    row = submitted_row(store, feed, "go")
    a.human("go")
    assert _settle(deps, store)[row["id"]]["state"] == states.DELIVERED
    a.continued_in(CONV_B)
    b.human("the new conversation opens")
    b.reply("and replies")
    got = _settle(deps, store)[row["id"]]
    assert (got["conv"], got["state"]) == (CONV_B, states.ANSWERED)


def test_a_non_plain_enqueue_with_an_id_binds_nothing_by_text(tmp_path: Path) -> None:
    from src.core.session_chat import matcher
    from src.core.timeline.model import Kind, Pos, TimelineEvent
    row = matcher.Tracked(row_id="r", state=states.UNCERTAIN, body="yes", conv="c", after=0, ids=frozenset({"d-1"}))
    other = TimelineEvent(pos=Pos(conv="c", offset=10, serial="s"), kind=Kind.QUEUE,
                          data={"op": "enqueue", "plain": False, "delivery_id": "d-other"})
    out = matcher.advance([row], [other], lambda e: "yes")
    assert out.changed == frozenset()
    mine = TimelineEvent(pos=Pos(conv="c", offset=20, serial="t"), kind=Kind.QUEUE,
                         data={"op": "enqueue", "plain": False, "delivery_id": "d-1"})
    assert matcher.advance([row], [mine], lambda e: "no match needed").rows[0].state == states.HELD_BY_CLAUDE


def test_an_unfinished_read_keeps_an_offer(tmp_path: Path) -> None:
    store = MemoryStore()
    row = store.insert({"id": "cr_1", "session_uuid": SESSION, "body": "x", "state": states.UNCERTAIN, "offer": "send_it",
                        "stop_kind": "stopped_before_enter", "bound_event": "c:main:5:0:u"})
    moved = asyncio.run(receipts._settle_offers(store, [store.get(row["id"])], at_end=False))
    assert not moved and store.get("cr_1")["offer"] == "send_it"
    assert asyncio.run(receipts._settle_offers(store, [store.get("cr_1")], at_end=True)) and store.get("cr_1")["offer"] is None


def test_a_command_lead_hidden_behind_a_control_character_is_still_a_command(tmp_path: Path, monkeypatch) -> None:
    import pytest

    from src.core.session_chat.ports import ChatRefused
    from src.core.timeline import gate
    from tests.python.session_chat.test_service import Rig

    monkeypatch.setattr(gate, "switch_on", lambda: True)
    rig = Rig(tmp_path)
    for text in ("\x00/clear", "\x07!ls", "  \x00 # note"):
        with pytest.raises(ChatRefused) as refused:
            rig.run(lambda text=text: rig.service.send(SESSION, text))
        assert refused.value.code == "command_not_supported" and routes.status_of(refused.value.code) == 422, repr(text)
    assert rig.store.rows == {}


def test_send_again_never_swaps_a_row_while_a_receipt_pass_is_running(tmp_path: Path, monkeypatch) -> None:
    from src.core.session_chat import service as service_mod
    from src.core.timeline import gate
    from tests.python.session_chat.test_service import Rig

    monkeypatch.setattr(gate, "switch_on", lambda: True)
    rig = Rig(tmp_path)
    monkeypatch.setattr(service_mod.receipts, "reconcile", lambda *_a, **_k: asyncio.sleep(0, result=False))
    stored = rig.store.insert({"id": "cr_u", "session_uuid": SESSION, "body": "hello", "state": states.UNCERTAIN, "reason": "x",
                               "replaces": None, "ids": "[]", "after": 0, "stop_kind": "unknown"})

    async def go() -> List[str]:
        async with rig.service._deps.lock_for(SESSION):
            task = asyncio.ensure_future(rig.service.send_again(stored["id"]))
            for _ in range(20):
                await asyncio.sleep(0)
            during = rig.store.get(stored["id"])["state"]
        await task
        return [during, rig.store.get(stored["id"])["state"]]

    assert asyncio.run(go()) == [states.UNCERTAIN, states.SUPERSEDED]
