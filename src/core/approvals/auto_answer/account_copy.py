
from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Optional, Pattern

import structlog

from src.core.account_switch import copy_prompt
from src.core.approvals import dev_channels
from src.core.session_startup_gate import SCREEN_ACCOUNT_COPY

logger = structlog.get_logger()

BELONGS_TITLE: str = "This session belongs to another account"
EXIT_LABEL: str = "Exit Claude Code"
CHANGE_LOGIN_LABEL: str = "Change login"
CONTINUE_LABEL: str = "Continue"
GO_BACK_LABEL: str = "Go Back"
_COPY_ROW: Pattern[str] = re.compile(r"^Copy to (?P<email>\S+@\S+) and continue$")
_LOGGED_IN: Pattern[str] = re.compile(r"Logged in as\s+(?P<email>\S+@\S+)")
_CONFIRM_QUESTION: Pattern[str] = re.compile(r"Copy this session to (?P<email>\S+@\S+)\?")
_RC_FLAG: Pattern[str] = re.compile(r"(?:^|\s)--remote-control(?:=|\s|$)")


def _labels(dialog: Any) -> list:
    return [str(getattr(r, "label", "")).strip() for r in getattr(dialog, "rows", ())]


def _is_account_copy(dialog: Any) -> bool:
    return (dialog is not None and getattr(dialog, "family", None) == "claude"
            and getattr(dialog, "startup_kind", None) == SCREEN_ACCOUNT_COPY)


def _copy_rows(dialog: Any) -> list:
    return [label for label in _labels(dialog) if _COPY_ROW.match(label)]


def is_belongs_dialog(dialog: Any) -> bool:
    if not _is_account_copy(dialog) or BELONGS_TITLE not in str(getattr(dialog, "question", "")):
        return False
    labels = _labels(dialog)
    return EXIT_LABEL in labels and CHANGE_LOGIN_LABEL in labels and len(_copy_rows(dialog)) == 1


def is_confirm_dialog(dialog: Any) -> bool:
    return (_is_account_copy(dialog) and sorted(_labels(dialog)) == sorted([CONTINUE_LABEL, GO_BACK_LABEL])
            and _CONFIRM_QUESTION.search(str(getattr(dialog, "question", ""))) is not None)


def copy_row_label(dialog: Any) -> str:
    return _copy_rows(dialog)[0]


def screen_email(dialog: Any) -> Optional[str]:
    if is_belongs_dialog(dialog):
        row = _COPY_ROW.match(_copy_rows(dialog)[0]).group("email")  # type: ignore[union-attr]
        line = _LOGGED_IN.search(str(getattr(dialog, "body", "")) + "\n" + str(getattr(dialog, "question", "")))
        return row if line is not None and line.group("email").casefold() == row.casefold() else None
    if is_confirm_dialog(dialog):
        return _CONFIRM_QUESTION.search(str(dialog.question)).group("email")  # type: ignore[union-attr]
    return None


_RESUME_ID: Pattern[str] = re.compile(r"(?:^|\s)(?:--resume|-r)[= ]([0-9A-Za-z-]{8,64})(?:\s|$)")


def resume_id_of(rows: Any) -> Optional[str]:
    found = {m.group(1) for r in rows for m in _RESUME_ID.finditer(str(getattr(r, "command", "") or ""))}
    return next(iter(found)) if len(found) == 1 else None


async def _conversation_moved(ctx: Any, note: Any, resume_id: str, info: Any) -> bool:
    if note.moved:
        return True
    work = getattr(getattr(info, "session", None), "working_dir", None)
    return await asyncio.to_thread(ctx.seams.owner_differs, note.account_id, resume_id, str(work) if work else None) is True


async def decide(ctx: Any, *, first: bool) -> Any:
    from src.core.approvals.auto_answer.rules import ALLOW, DECLINE, RETRY, WAIT, Verdict

    info = await ctx.info(ctx.session_id)
    tmux = str(getattr(info, "tmux_session", "") or "")
    if info is None or getattr(info, "agent_family", None) != "claude" or not tmux:
        return Verdict(WAIT, "not_measured")
    email = screen_email(ctx.dialog)
    if email is None:
        return Verdict(DECLINE, "email_unreadable")
    note = copy_prompt.claim(tmux, ctx.pane_pid)
    if note is None:
        return Verdict(DECLINE, "not_a_carnivore_move")
    if note.stage != (copy_prompt.STAGE_NEW if first else copy_prompt.STAGE_FIRST):
        return Verdict(DECLINE, "screen_one_not_answered_by_rule" if not first else "already_answered")
    claude = dev_channels.claude_rows_under(ctx.pane_pid, await asyncio.to_thread(ctx.seams.rows))
    if claude is None:
        return Verdict(RETRY, "process_unmeasured")
    if not claude:
        return Verdict(DECLINE, "no_claude_under_pane")
    resume_id = resume_id_of(claude)
    if resume_id is None or not copy_prompt.bind_resume(tmux, resume_id):
        return Verdict(DECLINE, "other_conversation")
    if first:
        seen = copy_prompt.saw_running_at_press(tmux, bool(await asyncio.to_thread(ctx.seams.launch_running, tmux)))
        if seen == 1:
            return Verdict(WAIT, "launch_running_once")
        if seen >= 2:
            copy_prompt.forget(tmux)
            return Verdict(DECLINE, "launch_running_normally")
    known = await asyncio.to_thread(ctx.seams.account_email, note.account_id)
    if known is None:
        return Verdict(DECLINE, "account_email_unknown")
    if known.casefold() != email.casefold():
        return Verdict(DECLINE, "email_mismatch")
    if first and not await _conversation_moved(ctx, note, resume_id, info):
        return Verdict(DECLINE, "conversation_not_moved")
    return Verdict(ALLOW, evidence="account_move")


async def _decided(ctx: Any, *, first: bool) -> Any:
    from src.core.approvals.auto_answer.rules import DECLINE

    verdict = await decide(ctx, first=first)
    if verdict.outcome == DECLINE:
        copy_prompt.mark_declined(await _tmux_of(ctx))
    return verdict


async def guard_first(ctx: Any) -> Any:
    return await _decided(ctx, first=True)


async def guard_second(ctx: Any) -> Any:
    return await _decided(ctx, first=False)


async def _tmux_of(ctx: Any) -> str:
    info = await ctx.info(ctx.session_id)
    return str(getattr(info, "tmux_session", "") or "")


async def before_first(ctx: Any) -> None:
    tmux = await _tmux_of(ctx)
    if tmux:
        copy_prompt.advance(tmux, copy_prompt.STAGE_FIRST)


async def undo_first(ctx: Any) -> None:
    tmux = await _tmux_of(ctx)
    if tmux:
        copy_prompt.advance(tmux, copy_prompt.STAGE_NEW)


async def expects(info: Any) -> bool:
    return bool(getattr(info, "agent_family", None) == "claude" and copy_prompt.has_note(str(getattr(info, "tmux_session", "") or "")))


async def after_second(ctx: Any) -> None:
    from src.core.session_titles.remote_control_reconnect import RECONNECTS

    info = await ctx.info(ctx.session_id)
    tmux = str(getattr(info, "tmux_session", "") or "")
    if tmux:
        copy_prompt.advance(tmux, copy_prompt.STAGE_DONE)
    claude = dev_channels.claude_rows_under(ctx.pane_pid, await asyncio.to_thread(ctx.seams.rows)) or []
    asked = any(_RC_FLAG.search(str(r.command or "")) for r in claude)
    name = str(getattr(info, "label", "") or "")
    queued = bool(asked and name) and RECONNECTS.queue_connect(ctx.session_id, name, now=time.time())
    logger.info("account_copy_answered", session_id=ctx.session_id, remote_control_asked=asked, remote_control_queued=queued)
