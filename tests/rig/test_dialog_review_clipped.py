
from __future__ import annotations

import pytest

from tests.helpers.scripted_model import ScriptedModel, Step
from tests.helpers.scripted_model.rig import RigSlot, binary_missing, claude_script, seed_claude_config
from tests.rig.test_dialog_answer import call, session_id
from tests.rig.test_dialog_multiq import wait_question

LONG = ["Staging cluster in the east region today and tomorrow and next week too",
        "Production canary at five percent today and tomorrow and next week too"]
ASK = {"questions": [
    {"question": "First?", "header": "One", "multiSelect": False,
     "options": [{"label": LONG[0], "description": "x"}, {"label": LONG[1], "description": "y"}]},
    {"question": "Second?", "header": "Two", "multiSelect": False,
     "options": [{"label": LONG[0], "description": "x"}, {"label": LONG[1], "description": "y"}]},
    {"question": "Which fruit?", "header": "Fruit", "multiSelect": False,
     "options": [{"label": "Apple", "description": "a"}, {"label": "Pear", "description": "b"}]}]}


def test_a_clipped_review_is_refused_not_reported_as_answered(rig_slot: RigSlot, tmp_path) -> None:
    if binary_missing("claude"):
        pytest.skip(binary_missing("claude"))
    with ScriptedModel([Step("RIG:clip", "AskUserQuestion", ASK)]) as model:
        cdir, cwork = tmp_path / "ccfg", tmp_path / "cw"
        cwork.mkdir()
        seed_claude_config(cdir, cwork)
        rig_slot.register_wrapper("rigclaude", "claude", claude_script(model.url, cdir))
        name = rig_slot.create_session("rigc", "rigclaude", cwork)
        sid = session_id(rig_slot, name)
        rig_slot.wait_for(name, "❯")
        rig_slot._tmux("resize-window", "-t", f"={name}:", "-x", "40", "-y", "16")
        rig_slot.type_line(name, "RIG:clip go")
        rig_slot.wait_for(name, "Staging cluster", 45)
        path = f"/api/v1/sessions/{sid}/dialog/answer"
        for text, choice in (("First?", None), ("Second?", None), ("Which fruit?", "Pear")):
            dialog = wait_question(rig_slot, sid, text)
            option = choice or dialog["options"][0]
            status, body = call(rig_slot, "POST", path, {"fingerprint": dialog["fingerprint"], "choice": {"option": option}})
            if choice is None:
                assert status == 200, (text, body, rig_slot.capture(name))
        assert status == 409 and "submit_not_confirmed" in str(body), (status, body, rig_slot.capture(name))
        assert "1. Submit answers" in rig_slot.capture(name)
