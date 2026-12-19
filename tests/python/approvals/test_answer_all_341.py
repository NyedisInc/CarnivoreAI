
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import List, Optional

import pytest

from src.core.approvals import answer_all as driver
from src.core.approvals.answer import AnswerRefused
from src.core.approvals.answer_all import QuestionAnswer, answer_all
from src.core.approvals.ask_questions import AskQuestions, parse_questions_input
from src.core.approvals.review_read import review_answers_by_header

REPLAYS = Path(__file__).resolve().parents[2] / "fixtures" / "approvals" / "claude_341_replay"
SCREENS = Path(__file__).resolve().parents[2] / "fixtures" / "approvals" / "claude_341"


def _options(*labels: str) -> list:
    return [{"label": x, "description": f"The {x} one."} for x in labels]


Q1 = {"question": "Should I delete the old backups now?", "header": "Delete", "multiSelect": False, "options": _options("Yes", "No")}
Q2 = {"question": "Which toppings do you want?", "header": "Toppings", "multiSelect": True, "options": _options("Cream", "Nuts", "Honey")}
Q3 = {"question": "Which fruit do you want?", "header": "Fruit", "multiSelect": False, "options": _options("Apple", "Pear")}


def asked(*questions: dict) -> AskQuestions:
    return AskQuestions("toolu_rig2", parse_questions_input({"questions": list(questions)}))


class Replay:

    def __init__(self, name: str, swap: Optional[tuple] = None) -> None:
        self.steps: List[dict] = json.loads((REPLAYS / name).read_text())["steps"]
        if swap is not None:
            for step in self.steps:
                step["screen"] = step["screen"].replace(*swap)
        self.at = 0
        self.keys: List[str] = []

    async def capture(self) -> str:
        return self.steps[self.at]["screen"]

    async def send(self, key: str) -> None:
        self.at += 1
        assert self.at < len(self.steps) and key == self.steps[self.at]["key"], (self.at, key)
        self.keys.append(key)


def run(replay: Replay, questions: AskQuestions, answers: List[QuestionAnswer], confirm=None) -> str:
    return asyncio.run(answer_all(asked=questions, answers=answers, capture=replay.capture, send=replay.send, confirm=confirm))


def proof(value: Optional[bool]):
    async def confirm(tool_use_id: str) -> Optional[bool]:
        assert tool_use_id == "toolu_rig2"
        return value
    return confirm


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver, "POLL_SECONDS", 0.0)


def test_all_the_questions_are_answered_and_the_untitled_review_is_checked_and_submitted() -> None:
    replay = Replay("three-questions-80.json")
    answers = [QuestionAnswer(option="No"), QuestionAnswer(options=("Nuts",)), QuestionAnswer(option="Pear")]
    assert run(replay, asked(Q1, Q2, Q3), answers) == "review"
    assert replay.keys[-1] == "\r" and replay.at == len(replay.steps) - 1


def test_a_review_that_does_not_match_the_answers_is_refused_before_anything_is_submitted() -> None:
    replay = Replay("three-questions-80.json", swap=("Delete:    No", "Delete:    Yes"))
    answers = [QuestionAnswer(option="No"), QuestionAnswer(options=("Nuts",)), QuestionAnswer(option="Pear")]
    with pytest.raises(AnswerRefused) as refused:
        run(replay, asked(Q1, Q2, Q3), answers)
    assert refused.value.reason == "review_mismatch" and replay.at < len(replay.steps) - 1


def test_the_review_lines_are_read_by_header_and_a_wrapped_strip_is_not_an_answer() -> None:
    for path in sorted(SCREENS.glob("2.1.341-submit-*.txt")):
        pairs = review_answers_by_header(path.read_text())
        assert pairs is not None and [h for h, _ in pairs] == ["Delete", "Toppings", "Fruit"], path.name


def test_a_lone_multi_select_that_closes_is_answered_only_when_the_transcript_says_so() -> None:
    answers = [QuestionAnswer(options=("Nuts",))]
    assert run(Replay("lone-multi-select-52.json"), asked(Q2), answers, proof(True)) == "direct"
    for value in (None, False):
        with pytest.raises(AnswerRefused) as refused:
            run(Replay("lone-multi-select-52.json"), asked(Q2), answers, proof(value))
        assert refused.value.reason == "submit_not_confirmed"


def test_a_lone_free_text_answer_is_proven_the_same_way() -> None:
    answers = [QuestionAnswer(other="maybe later")]
    assert run(Replay("lone-free-text-52.json"), asked(Q1), answers, proof(True)) == "direct"
    with pytest.raises(AnswerRefused) as refused:
        run(Replay("lone-free-text-52.json"), asked(Q1), answers, proof(None))
    assert refused.value.reason == "submit_not_confirmed"


def test_a_skipped_question_reads_not_answered_on_the_review() -> None:
    answers = [QuestionAnswer(), QuestionAnswer(options=("Nuts", "Honey")), QuestionAnswer(option="Pear")]
    assert run(Replay("skipped-question-52.json"), asked(Q1, Q2, Q3), answers) == "review"
    with pytest.raises(AnswerRefused) as refused:
        run(Replay("skipped-question-52.json", swap=("Not answered", "Yes")), asked(Q1, Q2, Q3), answers)
    assert refused.value.reason == "review_mismatch"


def test_a_narrow_pane_that_wraps_the_tab_strip_still_reads_and_submits() -> None:
    answers = [QuestionAnswer(option="No"), QuestionAnswer(options=("Nuts",)), QuestionAnswer(option="Pear")]
    assert run(Replay("three-questions-46.json"), asked(Q1, Q2, Q3), answers) == "review"


def test_two_questions_with_the_same_header_are_matched_by_position() -> None:
    twin = {**Q3, "header": "Delete"}
    answers = [QuestionAnswer(option="No"), QuestionAnswer(options=("Nuts",)), QuestionAnswer(option="Pear")]
    assert run(Replay("three-questions-80.json", swap=("Fruit", "Delete")), asked(Q1, Q2, twin), answers) == "review"


def test_a_label_holding_a_comma_is_one_item_in_the_review() -> None:
    comma = {**Q2, "options": _options("Cream", "Build, test and tag", "Honey")}
    answers = [QuestionAnswer(option="No"), QuestionAnswer(options=("Build, test and tag",)), QuestionAnswer(option="Pear")]
    assert run(Replay("three-questions-80.json", swap=("Nuts", "Build, test and tag")), asked(Q1, comma, Q3), answers) == "review"
