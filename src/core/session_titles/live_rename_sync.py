
from __future__ import annotations

from dataclasses import replace
from typing import Optional

import structlog

from src.core.claude_title_sync import TITLE_APPLIED, TITLE_BRANCH_KEPT, TitleApplication
from src.core.session_titles.live_rename import SOURCE_BRANCH_KEPT, LiveRenameQueue

logger = structlog.get_logger()

_ECHO: str = "the name carnivore typed with /rename, written back by claude: recorded, the visible title stays"
_OLD_NAME: str = "the name agreed before the pending live rename, written back by the live process: not a newer rename"


def guard_sync_verdict(queue: LiveRenameQueue, session_id: str, verdict: TitleApplication, *,
                       recorded_claude_title: Optional[str]) -> TitleApplication:
    queue.note_claude_side(session_id, recorded_claude_title)
    observed = (verdict.title or "").strip()
    echo = verdict.action == TITLE_APPLIED and queue.is_echo(session_id, observed)
    if echo:
        queue.forget_echo(session_id)
    if verdict.action != TITLE_APPLIED or not verdict.writes_visible_title:
        return verdict
    if echo:
        why = _ECHO
    elif observed == queue.held_from(session_id):
        why = _OLD_NAME
    else:
        return verdict
    logger.info("live_rename_write_back_recorded", session_id=session_id, reason=why)
    return replace(verdict, writes_visible_title=False, detail=why)


def follow_sync_verdict(queue: LiveRenameQueue, session_id: str, *, action: str, current_title: Optional[str],
                        writes_visible_title: bool) -> Optional[str]:
    if action == TITLE_BRANCH_KEPT and (current_title or "").strip():
        return "queued" if queue.queue(session_id, current_title or "", source=SOURCE_BRANCH_KEPT) else None
    if action == TITLE_APPLIED and writes_visible_title:
        queue.forget_echo(session_id)
        queue.release_guard(session_id)
        return "dropped" if queue.discard(session_id, "renamed_inside_claude") else None
    return None


def retry_held(queue: LiveRenameQueue, session_id: str, title_after: Optional[str],
               claude_title_after: Optional[str]) -> bool:
    queue.note_claude_side(session_id, claude_title_after)
    queue.settle_if_landed(session_id, claude_title_after)
    queue.note_agreement(session_id, title_after, claude_title_after)
    return queue.holds_retry(session_id, claude_title_after)
