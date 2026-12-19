from __future__ import annotations

import asyncio

from src.core.swarm import delivery, delivery_dropped
from tests.python.swarm.test_delivery_dropped import Port, posted  # noqa: F401


def _text(posted) -> str:
    return posted[0][3]


def test_a_wake_prompt_card_says_five_minutes_and_a_chat_card_thirty(posted):
    asyncio.run(delivery_dropped._post(2, "data", "wake_prompt", delivery_dropped.EXPIRED, 300.0))
    asyncio.run(delivery_dropped._post(2, "owner", "owner_chat", delivery_dropped.EXPIRED, 1800.0))
    assert "waited 5 minutes for" in posted[0][3] and "30 minutes" not in posted[0][3]
    assert "waited 30 minutes for" in posted[1][3]
    assert all("send it again when Loki is free" in card[3] for card in posted)


def test_an_unknown_wait_is_not_invented(posted):
    asyncio.run(delivery_dropped._post(2, "owner", "owner_chat", delivery_dropped.EXPIRED, None))
    assert "minutes" not in _text(posted) and "waited for the session" in _text(posted)


def test_a_refusal_that_may_have_pasted_asks_to_check_and_never_says_send_it_again(posted):
    asyncio.run(delivery_dropped._post(2, "owner", "owner_chat", delivery_dropped.REFUSED, None, True))
    text = _text(posted)
    assert "send it again" not in text and "check Loki's session first" in text and "may already have been delivered" in text


def test_a_refusal_that_pasted_nothing_says_so_and_may_be_sent_again(posted):
    asyncio.run(delivery_dropped._post(2, "owner", "owner_chat", delivery_dropped.REFUSED, None, False))
    assert "nothing was pasted. send it again when Loki is free." in _text(posted)


def test_announce_decides_by_the_refusal_code(monkeypatch):
    seen: list = []

    async def fake_post(*args):
        seen.append(args)

    monkeypatch.setattr(delivery_dropped, "_post", fake_post)
    args = (None, 2, "text", "owner_chat", "owner", None, None)

    async def run() -> None:
        for code in ("session_asleep", "returned_to_box", "delivery_uncertain", "paste_not_submitted", None):
            delivery_dropped.announce(args, delivery_dropped.REFUSED, code)
        delivery_dropped.announce(args, delivery_dropped.EXPIRED, None, 300.0)
        await asyncio.sleep(0.05)

    asyncio.run(run())
    from src.core.sessions.guarded_paste import NOTHING_PASTED_CODES

    maybe = [a[5] for a in seen]
    assert maybe[1:5] == [True, True, True, True] and maybe[5] is False
    assert maybe[0] is ("session_asleep" not in NOTHING_PASTED_CODES)
    assert seen[5][4] == 300.0


def test_the_queue_carries_the_window_it_was_given():
    assert delivery_dropped.window_of(delivery_dropped.Deadline(10.0, 300.0)) == 300.0
    assert delivery_dropped.window_of(10.0) is None
    assert delivery_dropped.Deadline(10.0, 300.0) < 11.0


def test_posting_the_card_cannot_start_another_delivery(posted, monkeypatch):
    from src.core.sessions import guarded_paste

    def boom(*_a, **_k):
        raise AssertionError("posting the dropped-text card started a delivery")

    monkeypatch.setattr(delivery, "deliver_text", boom)
    monkeypatch.setattr(delivery, "_attempt", boom)
    monkeypatch.setattr(guarded_paste, "paste_through_gates", boom)
    asyncio.run(delivery_dropped._post(2, "owner", "owner_chat", delivery_dropped.REFUSED, None, True))
    key, kind, title, text, ref = posted[0]
    assert kind == "info" and ref.partition(":")[0] != "question"
