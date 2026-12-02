import asyncio
from types import SimpleNamespace

from src.core.approvals.auto_answer import rules
from src.core.approvals.auto_answer.rules import ALLOW, DECLINE


def _ctx(grid_on, in_slot):
    info = SimpleNamespace(session=SimpleNamespace(working_dir="/tmp"), agent_family="claude", startup_gate=rules.GATE_AWAITING)

    async def read(_id):
        return info
    seams = SimpleNamespace(in_agent_slot=lambda _f: in_slot)
    return rules.Ctx("s", None, 1, "projects", read, seams, grid_on=grid_on)


def test_bypass_accept_in_a_job_folder_is_answered_with_the_box_off():
    assert asyncio.run(rules._bypass_accept_guard(_ctx(False, True))).outcome == ALLOW
    assert asyncio.run(rules._bypass_accept_guard(_ctx(False, False))).outcome == DECLINE
    assert asyncio.run(rules._bypass_accept_guard(_ctx(True, False))).outcome == ALLOW
