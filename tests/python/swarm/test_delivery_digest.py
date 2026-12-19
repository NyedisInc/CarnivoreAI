
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from src.core.swarm import delivery


def test_tells_queued_while_busy_are_pasted_as_one_digest_and_an_owner_message_keeps_its_own_paste(monkeypatch):
    monkeypatch.setattr(delivery, "RETRY_S", 0.01)
    pasted = []
    busy = {"on": True}

    async def fake_attempt(app_state, agent_id, text, source, authority, source_ref, owner_message_ref):
        if busy["on"]:
            return "retry", "pane_dialog_open"
        pasted.append((source, text))
        return "delivered", None

    monkeypatch.setattr(delivery, "_attempt", fake_attempt)
    sent = [("report 5 done", "report", "data", "report:5", None), ("deal request old", "huddle_tell", "data", "deal:17", None),
            ("report 6 done", "report", "data", "report:6", None), ("deal request new", "huddle_tell", "data", "deal:17", None),
            ("owner says hi", "owner_chat", "owner", None, "huddle:msg:1"), ("report 7 done", "report", "data", "report:7", None)]

    async def run():
        delivery._queues.clear()
        delivery._pending.clear()
        delivery._drainers.clear()
        for text, source, authority, ref, owner_ref in sent:
            out = await delivery.deliver_text(SimpleNamespace(), 88, text, source=source, authority=authority, source_ref=ref,
                                              owner_message_ref=owner_ref, window_s=5.0)
            assert out == "held"
        busy["on"] = False
        for _ in range(100):
            if len(pasted) == 3:
                break
            await asyncio.sleep(0.01)
        for task in list(delivery._drainers.values()):
            task.cancel()
        await asyncio.sleep(0)

    asyncio.run(run())
    assert [s for s, _ in pasted] == ["report", "owner_chat", "report"]
    digest = pasted[0][1]
    assert digest.startswith("3 messages arrived while you were busy")
    assert digest.index("report 5 done") < digest.index("report 6 done") < digest.index("deal request new")
    assert "deal request old" not in digest
    assert pasted[1][1] == "owner says hi" and pasted[2][1] == "report 7 done"
