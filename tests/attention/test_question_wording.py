
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from src.core.approvals.extract import extract_dialog
from src.core.attention.evidence import (
    FAMILY_CLAUDE,
    Evidence,
)
from src.core.attention.pane_markers import classify_pane_tail
from src.core.attention.registry_index import registry_for_session
from src.core.attention.resolve import resolve_attention
from src.core.attention.transcript_facts import FACTS_NO_RECORD, TranscriptFacts
from src.core.session_status import LIVENESS_LIVE
from src.core.hook_event_presentation import (
    hook_event_presentation,
    question_toast_title,
)

NOW = datetime(2026, 10, 3, 12, 0, 0, tzinfo=timezone.utc)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "approvals"
MULTI_PART_2 = (FIXTURES / "claude_multi_question.txt").read_text().replace("☐ Colour", "☒ Colour")


def _verdict(text: str):
    pane = classify_pane_tail(text.splitlines())
    evidence = Evidence(
        tmux_liveness=LIVENESS_LIVE,
        agent_family=FAMILY_CLAUDE,
        registry=registry_for_session(tmux_name="cloude_x-1", index={}),
        transcript=TranscriptFacts(verdict=FACTS_NO_RECORD),
        pane=pane,
        now=NOW,
        dialog=extract_dialog(text, FAMILY_CLAUDE) if pane.shows_dialog else None,
    )
    return resolve_attention(evidence)


def test_question_says_question_with_its_part_and_permission_keeps_its_wording() -> None:
    two_of_two = _verdict(MULTI_PART_2)
    assert (two_of_two.state, two_of_two.reason) == ("needs_user", "question")
    assert two_of_two.activity_hint == "question:2/2"
    assert question_toast_title(two_of_two.activity_hint) == "question 2 of 2 waiting"

    part_one = _verdict((FIXTURES / "claude_multi_question.txt").read_text())
    assert part_one.activity_hint == "question:1/2"

    single = _verdict((FIXTURES / "claude_single.txt").read_text())
    assert single.reason == "question" and single.activity_hint == "question"
    assert question_toast_title(single.activity_hint) == "question waiting"

    permission = _verdict((FIXTURES / "claude_permission.txt").read_text())
    assert permission.reason == "permission" and permission.activity_hint is None
    assert hook_event_presentation("PermissionRequest", {})[0] == "needs your permission"


def _raised_body(reason: str, monkeypatch) -> str:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from src.core.attention import wiring_builders

    recorded = {}
    manager = MagicMock()
    manager.record_toast.side_effect = lambda **kw: recorded.update(kw) or SimpleNamespace(session_id="s", id="t", model_dump_json=lambda: "{}")
    manager._toast_inbox.describe.return_value = None
    monkeypatch.setattr(wiring_builders.session_change_notice, "publish", lambda *a: None)
    monkeypatch.setattr(wiring_builders, "ToastNewMessage", lambda toast: SimpleNamespace(model_dump_json=lambda: "{}"))
    monkeypatch.setattr(wiring_builders, "detail_for", lambda *a: None)
    watcher = MagicMock()
    watcher.observation_for.return_value = None
    raise_toast = wiring_builders.make_raise_toast(manager, MagicMock(), lambda *a: None, object(), lambda: watcher)
    transition = SimpleNamespace(state="needs_user", reason=reason, verdict=SimpleNamespace(activity_hint="question"))
    raise_toast(SimpleNamespace(session_id="s"), "PermissionRequest", transition)
    return recorded["body"]


def test_a_question_alert_says_a_question_and_a_permission_keeps_its_words(monkeypatch) -> None:
    assert _raised_body("question", monkeypatch) == "Claude is asking you a question."
    assert _raised_body("permission", monkeypatch) == "Claude is asking for permission to act."
