
from __future__ import annotations

import asyncio

# ruff: noqa: F811
from src.core.swarm import body
from src.core.swarm.cards import ops, port as card_port
from tests.python.swarm.cards.test_card_board_actions import make
from tests.python.swarm.cards.test_card_enforcement import call, refused, sql_rows, world  # noqa: F401


def queued(w, title: str) -> int:
    cid = make(w, title)
    asyncio.run(ops.set_column(w.state, cid, {"column": "in_progress"}, by="owner"))
    return cid


def holder(cid: int):
    return (asyncio.run(card_port.get().card(cid)).get("holder") or {}).get("agent_id")


def test_no_card_id_deals_the_top_queued_card_and_a_lower_one_needs_a_reason(world):
    w = world
    top, lower = queued(w, "top work"), queued(w, "lower work")
    fixer = w.agents["fixer"]["id"]
    assert "not_top" in refused(w, "boss", "swarm_card_deal", card_id=lower, agent_id=fixer)
    assert holder(lower) is None
    assert call(w, "boss", "swarm_card_deal", agent_id=fixer)["card"]["id"] == top
    other = queued(w, "next work")
    call(w, "boss", "swarm_card_deal", card_id=other, agent_id=w.agents["kid"]["id"], reason="the kid already knows this code")
    detail = sql_rows(w, "SELECT detail FROM work_card_events WHERE item_id = ? AND kind = 'noted'", other)[0][0]
    assert f"ahead of #{lower}" in detail and "already knows this code" in detail


def test_a_card_in_a_specialists_domain_goes_to_that_specialist_unless_a_reason_is_given(world):
    w = world
    builder, fixer = w.agents["builder"]["id"], w.agents["fixer"]["id"]
    asyncio.run(body.run_db(lambda c: c.execute("UPDATE swarm_agents SET specialty = 'Icon Design', project_id = 16 WHERE id = ?", (builder,))))
    cid = queued(w, "icon design for the board header")
    assert "not_fit" in refused(w, "boss", "swarm_card_deal", card_id=cid, agent_id=fixer)
    call(w, "boss", "swarm_card_deal", card_id=cid, agent_id=fixer, reason="the specialist is busy on the release")
    assert holder(cid) == fixer
    detail = sql_rows(w, "SELECT detail FROM work_card_events WHERE item_id = ? AND kind = 'noted'", cid)[0][0]
    assert f"dealt to agent {fixer}" in detail and "busy on the release" in detail
    plain = queued(w, "fix the login page")
    assert call(w, "boss", "swarm_card_deal", card_id=plain, agent_id=fixer)["card"]["holder"]["agent_id"] == fixer


def test_a_batch_deal_deals_each_card_and_the_request_stays_open_until_the_queue_is_covered(world):
    w = world
    first, second, third = queued(w, "first"), queued(w, "second"), queued(w, "third")
    fixer, builder = w.agents["fixer"]["id"], w.agents["builder"]["id"]
    out = call(w, "boss", "swarm_card_deal", deals=[{"card_id": first, "agent_id": fixer}, {"card_id": second, "agent_id": builder}])["deals"]
    assert [d["card_id"] for d in out] == [first, second] and all("card" in d for d in out)
    assert holder(first) == fixer and holder(second) == builder and holder(third) is None

    def deal_row():
        return asyncio.run(card_port.get().policy_read("dealing", {"project_key": "16"}))["deal"]

    row = deal_row()
    assert row["state"] == "waiting" and "queue_not_covered" in row["reasons"]
    call(w, "boss", "swarm_card_deal", card_id=third, hold=True)
    assert deal_row()["state"] == "answered"


def test_a_card_after_another_is_not_dealt_until_that_one_is_done_and_a_loop_is_refused(world):
    from src.core.swarm.cards import dealer, sweep

    w = world
    later, first = queued(w, "later work"), queued(w, "first work")
    fixer, builder = w.agents["fixer"]["id"], w.agents["builder"]["id"]
    assert call(w, "boss", "swarm_card_after", card_id=later, after=[first], detail=True)["card"]["waits_on"] == [first]
    assert "cycle" in refused(w, "boss", "swarm_card_after", card_id=first, after=[later])
    assert "waits_on" in refused(w, "boss", "swarm_card_deal", card_id=later, agent_id=fixer, reason="try anyway")
    cards = asyncio.run(card_port.get().cards(list_keys=["16"]))
    assert later not in [c["id"] for c in dealer.queued_cards(cards)]
    assert call(w, "boss", "swarm_card_deal", agent_id=fixer)["card"]["id"] == first
    asyncio.run(ops.set_column(w.state, first, {"column": "done"}, by="owner"))
    assert asyncio.run(sweep.run(w.state))["unblocked"] == 1
    row = asyncio.run(card_port.get().policy_read("dealing", {"project_key": "16"}))["deal"]
    assert "unblocked" in row["reasons"]
    assert asyncio.run(sweep.run(w.state))["unblocked"] == 0
    call(w, "boss", "swarm_card_deal", card_id=later, agent_id=builder)
    assert holder(later) == builder


def test_a_card_that_names_no_specialty_goes_to_a_specialist_only_with_a_reason(world):
    w = world
    builder = w.agents["builder"]["id"]
    asyncio.run(body.run_db(lambda c: c.execute("UPDATE swarm_agents SET specialty = 'Icon Design', project_id = 16 WHERE id = ?", (builder,))))
    cid = queued(w, "fix the login page")
    assert "not_fit" in refused(w, "boss", "swarm_card_deal", card_id=cid, agent_id=builder)
    assert holder(cid) is None
    call(w, "boss", "swarm_card_deal", card_id=cid, agent_id=builder, reason="the only free agent and it knows this page")
    assert holder(cid) == builder


def test_a_spawn_with_a_card_gives_it_to_its_own_new_specialist_whatever_the_card_title_says(world):
    w = world
    builder = w.agents["builder"]["id"]
    asyncio.run(body.run_db(lambda c: c.execute("UPDATE swarm_agents SET specialty = 'Icon Design', project_id = 16 WHERE id = ?", (builder,))))
    child = asyncio.run(body.run_db(lambda c: dict(c.execute("SELECT * FROM swarm_agents WHERE id = ?", (builder,)).fetchone())))
    cid = queued(w, "fix the login page")
    asyncio.run(ops.mint_for_spawn(w.state, w.agents["boss"], child, title="fix the login page", text="", card_id=cid))
    assert holder(cid) == builder
