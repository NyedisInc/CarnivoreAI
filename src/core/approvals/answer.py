
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable, List, Optional, Tuple

from src.core.approvals.extract import (
    KIND_ASK, REVIEW_CONFIRM_LABEL, ROLE_OPTION, ROLE_OTHER, ROLE_SUBMIT, Dialog, extract_dialog, extract_review, squash)
from src.core.approvals.plain_answer import PLAIN_NO, plain_label
from src.core.approvals.review_compare import Pick, review_agrees
from src.core.approvals.review_read import has_submit_row, review_answers_by_header

UP, DOWN, ENTER, ESC, SPACE = "\x1b[A", "\x1b[B", "\r", "\x1b", " "

SETTLE_SECONDS: float = 0.15
ARROW_GAP_SECONDS: float = 0.05
ESC_GAP_SECONDS: float = 0.15
REVIEW_POLL_SECONDS: float = 2.0


class AnswerRefused(Exception):

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Choice:

    option: Optional[str] = None
    options: Optional[List[str]] = None
    other: Optional[str] = None
    dismiss: bool = False
    plain: Optional[str] = None

    @property
    def kind(self) -> str:
        if self.plain is not None:
            return f"plain_{self.plain}"
        return ("dismiss" if self.dismiss else "other" if self.other is not None
                else "options" if self.options is not None else "option")


Capture = Callable[[], Awaitable[Optional[str]]]
Send = Callable[[str], Awaitable[None]]


async def _read(capture: Capture, family: Optional[str], fingerprint: str) -> Dialog:
    dialog = extract_dialog(await capture(), family)
    if dialog is None:
        raise AnswerRefused("no_dialog")
    if dialog.fingerprint != fingerprint:
        raise AnswerRefused("dialog_changed")
    return dialog


async def _move_to(index: int, dialog: Dialog, read: Callable[[], Awaitable[Dialog]],
                   send: Send) -> Dialog:
    if dialog.cursor is None:
        raise AnswerRefused("cursor_unreadable")
    delta = index - dialog.cursor
    for _ in range(abs(delta)):
        await send(DOWN if delta > 0 else UP)
        await asyncio.sleep(ARROW_GAP_SECONDS)
    if delta:
        await asyncio.sleep(SETTLE_SECONDS)
        dialog = await read()
    if dialog.cursor != index:
        raise AnswerRefused("cursor_mismatch")
    return dialog


def _row_for(dialog: Dialog, label: str) -> int:
    found = dialog.label_matches(label)
    if len(found) > 1:
        raise AnswerRefused("ambiguous_option")
    if not found:
        raise AnswerRefused("no_such_option")
    return found[0]


def _answered_text(answered: Dialog, choice: Choice) -> tuple[List[Pick], Optional[str]]:
    if choice.other is not None:
        return [], choice.other
    labels = choice.options if choice.options is not None else [choice.option or ""]
    picked = [_row_for(answered, label) for label in labels]
    return [Pick(answered.rows[i].label, squash(answered.rows[i].label) + squash(answered.rows[i].description),
                 tuple(r.label for j, r in enumerate(answered.rows) if j != i and r.role == ROLE_OPTION)) for i in picked], None


def loop_time() -> float:
    return asyncio.get_running_loop().time()


async def _poll_review(answered: Dialog, capture: Capture) -> Optional[Tuple[Dialog, bool, List[Tuple[str, str]]]]:
    deadline, gone = loop_time() + REVIEW_POLL_SECONDS, 0
    while True:
        await asyncio.sleep(SETTLE_SECONDS)
        text = await capture() or ""
        review = extract_review(text)
        if review is not None:
            return review, True, []
        pairs = review_answers_by_header(text)
        dialog = extract_dialog(text, "claude")
        if pairs is not None and dialog is not None and dialog.index_of(REVIEW_CONFIRM_LABEL) is not None:
            return dialog, False, pairs
        if dialog is not None and dialog.fingerprint != answered.fingerprint:
            return None
        waiting = dialog is not None or has_submit_row(text)
        gone = 0 if waiting else gone + 1
        if gone >= 2:
            return None
        if loop_time() >= deadline:
            raise AnswerRefused("submit_not_confirmed")


async def _confirm_review(answered: Dialog, choice: Choice, capture: Capture, send: Send) -> None:
    if answered.kind != KIND_ASK:
        return
    found = await _poll_review(answered, capture)
    if found is None:
        return
    review, titled, pairs = found
    if not titled:
        texts_picks, typed = _answered_text(answered, choice)
        if not review_agrees(answered, texts_picks, typed, pairs):
            raise AnswerRefused("review_mismatch")
    fp = review.fingerprint
    read_one = extract_review if titled else (lambda t: extract_dialog(t, "claude"))

    async def read_review() -> Dialog:
        again = read_one(await capture() or "")
        if again is None or again.fingerprint != fp:
            raise AnswerRefused("dialog_changed")
        return again

    idx = review.index_of(REVIEW_CONFIRM_LABEL)
    if idx is None:
        raise AnswerRefused("no_such_option")
    await _move_to(idx, review, read_review, send)
    await send(ENTER)
    if not titled:
        deadline = loop_time() + REVIEW_POLL_SECONDS
        while True:
            await asyncio.sleep(SETTLE_SECONDS)
            left = read_one(await capture() or "")
            if left is None or left.fingerprint != fp:
                return
            if loop_time() >= deadline:
                raise AnswerRefused("submit_not_confirmed")


async def answer_dialog(*, family: Optional[str], fingerprint: str, choice: Choice,
                        capture: Capture, send: Send) -> Dialog:
    first = await _read(capture, family, fingerprint)

    async def read() -> Dialog:
        return await _read(capture, family, fingerprint)

    if choice.plain is not None:
        label = plain_label(first, choice.plain)
        if label is None and choice.plain != PLAIN_NO:
            raise AnswerRefused("no_plain_yes")
        choice = Choice(option=label) if label is not None else Choice(dismiss=True)
    if choice.dismiss:
        await send(ESC)
        await asyncio.sleep(ESC_GAP_SECONDS)
        return first
    if choice.other is not None:
        if first.multi_select:
            raise AnswerRefused("other_needs_single_select")
        idx = first.index_of_role(ROLE_OTHER)
        if idx is None:
            raise AnswerRefused("no_other_row")
        await _move_to(idx, first, read, send)
        await send(choice.other)
        await asyncio.sleep(SETTLE_SECONDS)
        await send(ENTER)
        await _confirm_review(first, choice, capture, send)
        return first
    labels = choice.options if choice.options is not None else [choice.option or ""]
    if not first.multi_select:
        if len(labels) != 1:
            raise AnswerRefused("not_multi_select")
        idx = _row_for(first, labels[0])
        await _move_to(idx, first, read, send)
        await send(ENTER)
        await _confirm_review(first, choice, capture, send)
        return first
    wanted = {_row_for(first, label) for label in labels}
    dialog = first
    for i, row in enumerate(first.rows):
        if row.role != ROLE_OPTION or dialog.rows[i].checked == (i in wanted):
            continue
        dialog = await _move_to(i, dialog, read, send)
        await send(SPACE)
        await asyncio.sleep(SETTLE_SECONDS)
        dialog = await read()
        if dialog.rows[i].checked != (i in wanted):
            raise AnswerRefused("toggle_failed")
    if any(r.checked != (i in wanted) for i, r in enumerate(dialog.rows) if r.role == ROLE_OPTION):
        raise AnswerRefused("toggle_failed")
    submit = dialog.index_of_role(ROLE_SUBMIT)
    if submit is None:
        raise AnswerRefused("no_submit_row")
    await _move_to(submit, dialog, read, send)
    await send(ENTER)
    await _confirm_review(first, choice, capture, send)
    return first
