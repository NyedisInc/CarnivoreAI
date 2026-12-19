import asyncio
from pathlib import Path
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


def test_trust_repository_screen_is_answered_only_in_a_job_folder():
    from src.core.approvals.extract import extract_dialog

    text = (Path(__file__).parents[2] / "fixtures" / "startup_screens" / "trust_dialog_repository.txt").read_text()
    dialog = extract_dialog(text, "claude")
    assert rules.rules_for(dialog)[0].label == rules.TRUST_REPOSITORY_YES_LABEL
    work = "/Users/alice/.carnivore/jobs/folders/Carnivore.ai-00000000/slot1"

    def ctx(in_slot, folder=work):
        info = SimpleNamespace(session=SimpleNamespace(working_dir=folder), agent_family="claude", startup_gate=rules.GATE_AWAITING)

        async def read(_id):
            return info
        return rules.Ctx("s", dialog, 1, "projects", read, SimpleNamespace(in_agent_slot=lambda _f: in_slot), grid_on=False)

    assert asyncio.run(rules._trust_repository_guard(ctx(True))).outcome == ALLOW
    assert asyncio.run(rules._trust_repository_guard(ctx(False))).outcome == DECLINE
    assert asyncio.run(rules._trust_repository_guard(ctx(True, "/other/slot2"))).outcome == DECLINE
