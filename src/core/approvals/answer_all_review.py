
from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional, Sequence, Tuple

from src.core.approvals.answer import AnswerRefused
from src.core.approvals.ask_questions import AskQuestion, AskQuestions
from src.core.approvals.extract import squash
from src.core.approvals.review_compare import Pick, review_matches, shows_picks

if TYPE_CHECKING:
    from src.core.approvals.answer_all import QuestionAnswer


def expected_answer(q: AskQuestion, a: "QuestionAnswer") -> str:
    if not q.multi_select:
        label = next((o.label for o in q.options if squash(o.label) == squash(a.option or "")), None)
        return a.other if a.other is not None else label or ""
    picked = [o.label for o in q.options if squash(o.label) in {squash(w) for w in (a.options or ())}]
    return ", ".join([*picked, *([a.other] if a.other is not None else [])])


def _review_line_is(q: AskQuestion, a: "QuestionAnswer", line: str, blank: str) -> bool:
    if not q.multi_select or not (a.options or a.other is not None):
        return review_matches(line, expected_answer(q, a) or blank, False)
    wanted = {squash(w) for w in (a.options or ())}
    picks = [Pick(o.label) for o in q.options if squash(o.label) in wanted]
    return shows_picks(line, [*picks, *([Pick(a.other)] if a.other is not None else [])], True)


def review_lines(asked: AskQuestions, pairs: List[Tuple[str, str]], blank: str) -> List[Optional[str]]:
    if blank:
        if len(pairs) != len(asked.questions) or any(squash(h) != squash(q.header) for (h, _), q in zip(pairs, asked.questions)):
            raise AnswerRefused("review_mismatch")
        return [a for _, a in pairs]
    have = {squash(q): a for q, a in pairs}
    if len(have) != len(pairs) or "" in have:
        raise AnswerRefused("review_mismatch")
    return [have.get(squash(q.question)) for q in asked.questions]


def check_review(asked: AskQuestions, answers: Sequence["QuestionAnswer"], pairs: List[Tuple[str, str]], warned: Optional[bool], blank: str) -> None:
    n = len(asked.questions)
    left_out = sum(a.skipped for a in answers)
    listed = n if blank else n - left_out
    if (warned is not None and warned != (left_out > 0)) or len(pairs) != listed or any(not a for _, a in pairs):
        raise AnswerRefused("review_mismatch")
    for q, a, line in zip(asked.questions, answers, review_lines(asked, pairs, blank)):
        if a.skipped:
            if (line is not None) != bool(blank) or (blank and squash(line) != squash(blank)):
                raise AnswerRefused("review_mismatch")
            continue
        if not _review_line_is(q, a, line or "", blank):
            raise AnswerRefused("review_mismatch")
