
from __future__ import annotations

import pytest

from tests.helpers.scripted_model import ScriptedModel, Step
from tests.helpers.scripted_model.rig import RigSlot, binary_missing, claude_script, seed_claude_config
from tests.rig.test_dialog_answer import call, session_id, tool_results, wait_for
from tests.rig.test_dialog_multiq import wait_question
from tests.rig.test_dialog_narrow import narrow

LONG = "Delete the old backups from the production cluster"
TWO = {"questions": [
    {"question": "Ship it?", "header": "Delete", "multiSelect": False,
     "options": [{"label": "Yes, ship it today", "description": "now"}, {"label": "No", "description": "later"}]},
    {"question": "Which steps?", "header": "Delete", "multiSelect": True,
     "options": [{"label": "Build, test and tag", "description": "a"}, {"label": "Push", "description": "b"},
                 {"label": LONG, "description": "c"}]}]}


def _run(rig_slot: RigSlot, tmp_path, width: bool, picks: list, expect: list) -> None:
    if binary_missing("claude"):
        pytest.skip(binary_missing("claude"))
    with ScriptedModel([Step("RIG:two", "AskUserQuestion", TWO)]) as model:
        cdir, cwork = tmp_path / "ccfg", tmp_path / "cw"
        cwork.mkdir()
        seed_claude_config(cdir, cwork)
        rig_slot.register_wrapper("rigclaude", "claude", claude_script(model.url, cdir))
        name = rig_slot.create_session("rigr", "rigclaude", cwork)
        sid = session_id(rig_slot, name)
        rig_slot.wait_for(name, "❯")
        if width:
            narrow(rig_slot, name)
        rig_slot.type_line(name, "RIG:two go")
        path = f"/api/v1/sessions/{sid}/dialog/answer"
        shown = wait_question(rig_slot, sid, "Ship it?")
        status, body = call(rig_slot, "POST", path, {"fingerprint": shown["fingerprint"], "choice": {"option": "Yes, ship it today"}})
        assert status == 200, (body, rig_slot.capture(name))
        shown = wait_question(rig_slot, sid, "Which steps?")
        status, body = call(rig_slot, "POST", path, {"fingerprint": shown["fingerprint"], "choice": {"options": picks}})
        assert status == 200, (body, rig_slot.capture(name))
        wait_for(lambda: all(w in tool_results(model) for w in expect),
                 "the model never saw the answers " + rig_slot.capture(name), 30)


def test_same_header_and_comma_labels_are_submitted(rig_slot: RigSlot, tmp_path) -> None:
    _run(rig_slot, tmp_path, False, ["Build, test and tag", "Push"], ["Yes, ship it today", "Build, test and tag", "Push"])


def test_a_cut_multi_select_label_given_in_full_is_ticked(rig_slot: RigSlot, tmp_path) -> None:
    _run(rig_slot, tmp_path, True, ["Push", LONG], ["Yes, ship it today", "Push", LONG])
