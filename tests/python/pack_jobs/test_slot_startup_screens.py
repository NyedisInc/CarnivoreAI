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


REPO = "/Users/alice/carnivore-projects/Carnivore.ai"
SLOT = "/Users/alice/.carnivore/jobs/folders/Carnivore.ai-00000000/slot1"


def _fixture(name):
    return (Path(__file__).parents[2] / "fixtures" / "startup_screens" / name).read_text()


def _verdict(text, *, repository=REPO, folder=SLOT, grid_on=False):
    from src.core.approvals.extract import extract_dialog

    dialog = extract_dialog(text, "claude")
    (rule,) = rules.rules_for(dialog)
    assert rule.label == "Yes, I trust this repository"
    info = SimpleNamespace(session=SimpleNamespace(working_dir=folder), agent_family="claude", startup_gate=rules.GATE_AWAITING)

    async def read(_id):
        return info
    return asyncio.run(rule.guard(rules.Ctx("s", dialog, 1, "projects", read, SimpleNamespace(slot_repository=lambda _f: repository), grid_on=grid_on)))


def test_the_redrawn_repository_screen_is_answered_only_for_a_carried_job_folder():
    text = _fixture("trust_repository.txt")
    assert _verdict(text).outcome == ALLOW
    assert _verdict("Trust this repository?\n\n /old/one\n" + text).outcome == ALLOW
    assert [_verdict(text, repository=None, grid_on=on).outcome for on in (False, True)] == [DECLINE, DECLINE]
    for wrong in (text.replace(REPO, "/Users/alice/other"), text.replace(REPO, REPO + "/sub"), text.replace(REPO, "/Users/alice/carnivore-projects"),
                  text.replace(SLOT, SLOT[:-1] + "2"), text.replace(SLOT, SLOT + "/sub")):
        assert _verdict(wrong).outcome == DECLINE
    for odd in (text.replace(REPO, REPO[:20] + "…"), text.replace("-projects/", "-projects/\n "), text.replace(REPO, "Carnivore.ai"),
                text.replace(" Opened from", " This repository runs 2 hooks\n Opened from"), text.replace(" Opened from " + SLOT + "\n", ""),
                text.replace("can run code", "can run your code")):
        assert odd != text and _verdict(odd).outcome == rules.RETRY


def test_the_redrawn_folder_screen_is_never_pressed_by_a_rule():
    from src.core.approvals.extract import extract_dialog
    from src.core.swarm.auto_trust import is_claude_trust_dialog

    dialog = extract_dialog(_fixture("trust_folder.txt"), "claude")
    assert dialog is not None and not rules.rules_for(dialog) and not is_claude_trust_dialog(dialog)
