
from __future__ import annotations

from typing import Any, Dict, List

from src.core.timeline import step_view
from tests.python.timeline.exposure_helpers import append
from tests.python.timeline.steps_support import SECRET, answer, calls, step_ids, tu


def _url(path: str) -> str:
    return f"/api/v1/sessions/ses_1/timeline/{path}"


def _ask(texts: List[str]) -> Dict[str, Any]:
    return {"questions": [{"question": t, "header": f"Q{i}", "multiSelect": False,
                           "options": [{"label": "red", "description": "a color"}, {"label": "blue", "description": "another"}]} for i, t in enumerate(texts, 1)]}


def _answered(call_id: str, second: int, pairs: Dict[str, str]) -> Dict[str, Any]:
    said = ", ".join(f'"{q}"="{a}"' for q, a in pairs.items())
    return answer(second, call_id, f"User has answered your questions: {said}. You can now continue with the user's answers in mind.", answers=pairs)


def _read(client: Any, event_id: str) -> Dict[str, Dict[str, Any]]:
    listed = client.get(_url("steps"), params={"ids": event_id}).json()["steps"][0]
    return {"list": listed, "detail": client.get(_url(f"steps/{event_id}")).json()}


def test_three_questions_each_carry_header_question_and_the_answer_chosen(api) -> None:
    client, main = api
    asked = ["which color?", "which size?", "what name?"]
    append(main, [calls(1, tu("q1", "AskUserQuestion", **_ask(asked))), _answered("q1", 2, {"which color?": "red", "which size?": "small", "what name?": "Ada"})])
    both = _read(client, step_ids(client, _url)["q1"])
    for read in both.values():
        assert read["kind"] == "question" and read["target"] == "which color?"
        assert read["questions"] == [{"header": "Q1", "question": "which color?", "answer": "red"},
                                     {"header": "Q2", "question": "which size?", "answer": "small"},
                                     {"header": "Q3", "question": "what name?", "answer": "Ada"}]


def test_a_single_question_keeps_its_one_entry_and_its_target(api) -> None:
    client, main = api
    append(main, [calls(1, tu("q1", "AskUserQuestion", **_ask(["which one?"]))), _answered("q1", 2, {"which one?": "blue"})])
    read = _read(client, step_ids(client, _url)["q1"])["list"]
    assert read["target"] == "which one?" and read["questions"] == [{"header": "Q1", "question": "which one?", "answer": "blue"}]


def test_a_question_with_no_answer_yet_or_a_refused_ask_has_no_answer(api) -> None:
    client, main = api
    append(main, [calls(1, tu("open", "AskUserQuestion", **_ask(["first?", "second?"]))),
                  calls(2, tu("no", "AskUserQuestion", **_ask(["third?"]))), answer(3, "no", "The user doesn't want to proceed", error=True)])
    ids = step_ids(client, _url)
    assert [q["answer"] for q in _read(client, ids["open"])["list"]["questions"]] == [None, None]
    assert [q["answer"] for q in _read(client, ids["no"])["list"]["questions"]] == [None]


def test_every_text_is_redacted_and_the_list_is_bounded(api) -> None:
    client, main = api
    asked = [f"question {i}?" for i in range(1, 13)]
    asked[0] = f"is {SECRET} the key?"
    pairs = {q: "x" * 5000 for q in asked}
    pairs[asked[0]] = f"it is {SECRET}"
    append(main, [calls(1, tu("q1", "AskUserQuestion", **_ask(asked))), _answered("q1", 2, pairs)])
    both = _read(client, step_ids(client, _url)["q1"])
    for read in both.values():
        assert SECRET not in str(read)
        assert len(read["questions"]) == step_view.QUESTIONS_KEPT
        assert all(len(q["answer"]) <= step_view.QUESTION_TEXT_CHARS for q in read["questions"])


def test_a_step_that_is_not_a_question_has_no_questions_field(api) -> None:
    client, main = api
    append(main, [calls(1, tu("r1", "Read", file_path="/a")), answer(2, "r1", "fine")])
    read = _read(client, step_ids(client, _url)["r1"])
    assert "questions" not in read["list"] and "questions" not in read["detail"]
