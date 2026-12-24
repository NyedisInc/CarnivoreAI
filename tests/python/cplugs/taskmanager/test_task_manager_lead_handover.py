
from __future__ import annotations

import asyncio

import pytest

from src.plugins.host import runtime
from src.plugins.taskmanager.roles import gone, handover, lead, port as roles_port
from src.plugins.taskmanager.roles.store import RoleStore
from tests.python.cplugs.taskmanager.roles_rig import SwarmStub, aged, give_asleep, give_rows, use_swarm
from tests.python.cplugs.taskmanager.test_task_manager_routes import app, client  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_tags import store_of


@pytest.fixture
def ctx(app, monkeypatch):
    give_asleep(monkeypatch, [{"session_uuid": "u-sleepy", "project_id": 12, "name": "Sleepy"}])
    give_rows(app, [aged("ses_lead", 12, 9), aged("ses_b", 12, 1)])
    use_swarm(monkeypatch, SwarmStub())
    context = runtime.host_for(app).context("taskmanager", background=True)
    roles_port.register(context)
    yield context
    roles_port.unregister()


def seat(app):
    return RoleStore(store_of(app)).seat("12")


def test_the_seat_goes_to_the_first_heir_that_stands(app, ctx):
    RoleStore(store_of(app)).set_lead("12", "ses_lead", lead.BY_OWNER)
    heir = asyncio.run(handover.hand_over(ctx, "ses_lead", ["u-gone", "u-sleepy", "ses_b"]))
    assert heir == "u-sleepy" and seat(app).lead_key == "u-sleepy"


def test_a_handover_asks_no_question_and_makes_no_carrier_task(app, ctx):
    RoleStore(store_of(app)).set_lead("12", "ses_lead", lead.BY_OWNER)
    asyncio.run(handover.hand_over(ctx, "ses_lead", ["ses_b"]))
    assert asyncio.run(gone.check(ctx)) == []
    assert [i for i in store_of(app).list_items("12")["items"] if i["title"] == gone.CARRIER_TITLE] == []


def test_a_session_that_holds_no_seat_moves_nothing(app, ctx):
    RoleStore(store_of(app)).set_lead("12", "ses_b", lead.BY_OWNER)
    assert asyncio.run(handover.hand_over(ctx, "ses_lead", ["u-sleepy"])) is None and seat(app).lead_key == "ses_b"


def test_a_project_led_by_its_swarm_agent_is_left_to_the_gone_check(app, ctx, monkeypatch):
    use_swarm(monkeypatch, SwarmStub(project_agents={"12": "ses_lead"}))
    RoleStore(store_of(app)).set_lead("12", "ses_lead", lead.BY_AGENT)
    assert asyncio.run(handover.hand_over(ctx, "ses_lead", ["ses_b"])) is None and seat(app).lead_key == "ses_lead"


def test_the_port_reports_who_holds_a_seat_and_hands_over(app, ctx):
    RoleStore(store_of(app)).set_lead("12", "ses_lead", lead.BY_OWNER)
    port = roles_port.RolesPort(ctx)
    assert asyncio.run(port.holds_lead("ses_lead")) is True and asyncio.run(port.holds_lead("ses_b")) is False
    assert asyncio.run(port.hand_over_lead(None, "ses_lead", ["ses_b"])) == "ses_b"
