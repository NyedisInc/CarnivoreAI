
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import structlog

from src.core.claude_title_sync import (
    TITLE_APPLIED,
    TITLE_BASELINE_RECORDED,
    TITLE_BRANCH_KEPT,
    TITLE_NOT_MEASURED,
    decide_title_application,
    read_newest_custom_title,
    registry_user_title,
)
from src.core.session_titles.branch_title import automatic_branch_title_for_row
from src.core.sessions.lazy_write import DatastoreNotWritable, lazy_datastore

logger = structlog.get_logger()

SYNC_NO_SESSION: str = "no_session"

SYNC_NO_CONVERSATION: str = "no_conversation"

SYNC_NO_TRANSCRIPT: str = "no_transcript"

SYNC_UNAVAILABLE: str = "unavailable"

SYNC_RAN: str = "ran"

_TRANSCRIPT_PATHS: Dict[str, str] = {}


@dataclass(frozen=True)
class TitleSyncResult:

    outcome: str
    action: Optional[str] = None
    title: Optional[str] = None
    broadcast_title: Optional[str] = None
    detail: Optional[str] = None
    retry: Optional[Any] = None


def _tmux_name_for(session_manager: Any, session_id: str) -> Optional[str]:
    sess = session_manager._registry.get_session(session_id)
    name = getattr(sess, "tmux_session", None) if sess else None
    if name:
        return str(name)
    authority = getattr(session_manager, "hook_tokens", None)
    name = authority.name_for(session_id) if authority is not None else None
    if name:
        return str(name)
    return session_id or None


def _transcript_path_for(uuid: str, working_dir: Optional[str]) -> Optional[str]:
    cached = _TRANSCRIPT_PATHS.get(uuid)
    if cached:
        return cached

    from src.core.session_transcript_presence import conversation_presence

    presence = conversation_presence(uuid, working_dir=working_dir)
    if presence.path is None:
        return None
    resolved = str(presence.path)
    _TRANSCRIPT_PATHS[uuid] = resolved
    return resolved


def _parse_created_at(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _registry_evidence(
    observed: Optional[str],
    *,
    tmux_name: str,
    uuid: str,
    row_id: int,
    current_title: Optional[str],
    claude_title: Optional[str],
    created_at: Any,
) -> Tuple[Optional[str], bool]:
    recorded = (claude_title or "").strip() or None
    if not observed or observed == (current_title or "").strip():
        return None, False
    if recorded is not None and recorded != observed:
        return None, False

    from src.core.attention.registry_index import registry_for_session

    record = registry_for_session(tmux_name=tmux_name, claude_session_uuid=uuid)
    user_title = registry_user_title(
        record, row_created_at=_parse_created_at(created_at)
    )
    if user_title is None or recorded is None:
        return user_title, False

    from src.core import claude_rename_retry_store as retry_store

    mark = retry_store.mark_for(
        retry_store.resolve_state_dir(), f"{uuid}:{row_id}"
    )
    return user_title, mark is not None and mark.agreed_title == recorded


def _agy_evidence(
    observed: Optional[str],
    *,
    uuid: str,
    row_id: int,
    current_title: Optional[str],
    claude_title: Optional[str],
    created_at: Any,
) -> Tuple[Optional[str], bool]:
    recorded = (claude_title or "").strip() or None
    if not observed or observed == (current_title or "").strip():
        return None, False
    if recorded is not None and recorded != observed:
        return None, False

    from src.core.agy.title import user_rename_title

    user_title = user_rename_title(
        uuid, row_created_at=_parse_created_at(created_at)
    )
    if user_title is None or recorded is None:
        return user_title, False

    from src.core import claude_rename_retry_store as retry_store

    mark = retry_store.mark_for(
        retry_store.resolve_state_dir(), f"{uuid}:{row_id}"
    )
    return user_title, mark is not None and mark.agreed_title == recorded


def _guard_live_rename(session_id: str, verdict: Any, recorded: Optional[str]) -> Any:
    from src.core.session_titles import live_rename, live_rename_sync

    return live_rename_sync.guard_sync_verdict(live_rename.LIVE_RENAMES, session_id, verdict,
                                               recorded_claude_title=recorded)


def _follow_live_rename(session_id: str, verdict: Any, current_title: Optional[str]) -> None:
    from src.core.session_titles import live_rename, live_rename_sync

    live_rename_sync.follow_sync_verdict(live_rename.LIVE_RENAMES, session_id, action=verdict.action,
                                         current_title=current_title, writes_visible_title=verdict.writes_visible_title)


def _live_rename_retry_route(session_manager: Any, session_id: str) -> Any:
    import functools  # noqa: PLC0415

    from src.core.session_titles import live_rename  # noqa: PLC0415
    from src.core.session_titles.live_rename_wiring import retry_route  # noqa: PLC0415

    return functools.partial(retry_route, session_manager._registry, session_id,
                             wrappers_reader=session_manager._wrappers_reader, queue=live_rename.LIVE_RENAMES)


def _note_live_retry_exhausted(session_id: str, retry: Any) -> None:
    from src.core.claude_rename_retry import RETRY_EXHAUSTED  # noqa: PLC0415
    from src.core.session_titles import live_rename  # noqa: PLC0415
    from src.core.session_titles.live_rename_wiring import note_retry_exhausted  # noqa: PLC0415

    if retry.verdict == RETRY_EXHAUSTED and retry.label:
        note_retry_exhausted(session_id, str(retry.label), queue=live_rename.LIVE_RENAMES)


def _live_rename_holds_retry(session_id: str, title_after: Optional[str], claude_title_after: Optional[str]) -> bool:
    from src.core.session_titles import live_rename, live_rename_sync

    return live_rename_sync.retry_held(live_rename.LIVE_RENAMES, session_id, title_after, claude_title_after)


def sync_claude_title(session_manager: Any, session_id: str) -> TitleSyncResult:
    tmux_name = _tmux_name_for(session_manager, session_id)
    if not tmux_name:
        return TitleSyncResult(
            SYNC_NO_SESSION,
            detail="no tmux name for this session, so no row can be keyed",
        )

    conn = None
    try:
        conn = lazy_datastore(session_manager)
        if conn is None:
            return TitleSyncResult(
                SYNC_UNAVAILABLE,
                detail="the datastore could not be opened for writing",
            )

        from src.core.session_store import identity_for_live_name

        identity = identity_for_live_name(
            conn,
            socket=session_manager.tmux_socket_name(),
            name=tmux_name,
        )
        if not identity:
            return TitleSyncResult(
                SYNC_NO_CONVERSATION,
                detail="no instance row for this tmux name",
            )

        row = conn.execute(
            "SELECT claude_session_uuid, title, claude_title, working_dir, "
            "agent_family, created_at, agent_type FROM sessions WHERE id = ?",
            (identity["id"],),
        ).fetchone()
        if row is None:
            return TitleSyncResult(
                SYNC_NO_CONVERSATION,
                detail="the identified row disappeared between two reads",
            )

        row_id = identity["id"]
        uuid, current_title, claude_title, working_dir, agent_family = (
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
        )
        created_at = row[5]
        if not uuid:
            return TitleSyncResult(
                SYNC_NO_CONVERSATION,
                detail=(
                    "no claude conversation is bound to this row yet, so "
                    "there is no transcript to read a name out of"
                ),
            )

        from src.core.agy.identity import row_is_agy

        is_agy = row_is_agy({"agent_family": agent_family, "agent_type": row[6]})
        path = None if is_agy else _transcript_path_for(str(uuid), working_dir)
        if not is_agy and not path:
            return TitleSyncResult(
                SYNC_NO_TRANSCRIPT,
                detail=(
                    "a conversation uuid is recorded but no transcript "
                    "for it is on this machine"
                ),
            )

        if is_agy:
            from src.core.agy.title import read_title

            read = read_title(str(uuid))
            automatic_branch = False
            user_title, ordered = _agy_evidence(
                read.title if read.found else None,
                uuid=str(uuid),
                row_id=row_id,
                current_title=current_title,
                claude_title=claude_title,
                created_at=created_at,
            )
        else:
            read = read_newest_custom_title(path)
            automatic_branch = read.found and automatic_branch_title_for_row(
                read.title,
                visible=current_title,
                recorded=claude_title,
                transcript_branched=read.derived_via_branch,
                tmux_name=tmux_name,
                claude_session_uuid=str(uuid),
            )
            user_title, ordered = _registry_evidence(
                read.title if read.found else None,
                tmux_name=tmux_name,
                uuid=str(uuid),
                row_id=row_id,
                current_title=current_title,
                claude_title=claude_title,
                created_at=created_at,
            )
        verdict = decide_title_application(
            read,
            current_title=current_title,
            recorded_claude_title=claude_title,
            registry_user_title=user_title,
            browser_rename_ordered=ordered,
            automatic_branch_title=bool(automatic_branch),
        )
        verdict = _guard_live_rename(session_id, verdict, claude_title)

        def _with_retry(
            result: TitleSyncResult,
            *,
            effective_title: Optional[str],
            effective_claude_title: Optional[str],
        ) -> TitleSyncResult:
            from src.core.claude_rename_retry_apply import run_rename_retry

            retry = run_rename_retry(
                session_id=session_id,
                row_id=row_id,
                title=effective_title,
                claude_title=effective_claude_title,
                claude_uuid=str(uuid),
                agent_family=agent_family,
                sync_action=verdict.action,
                live_rename_held=_live_rename_holds_retry(session_id, effective_title, effective_claude_title),
                live_route=_live_rename_retry_route(session_manager, session_id),
            )
            _note_live_retry_exhausted(session_id, retry)
            return replace(result, retry=retry)

        if verdict.action == TITLE_NOT_MEASURED:
            return _with_retry(
                TitleSyncResult(
                    SYNC_RAN, action=verdict.action, detail=verdict.detail
                ),
                effective_title=current_title,
                effective_claude_title=claude_title,
            )

        if verdict.action in (TITLE_BASELINE_RECORDED, TITLE_BRANCH_KEPT):
            from src.core.db import transaction

            with transaction(conn):
                conn.execute(
                    "UPDATE sessions SET claude_title = ? WHERE id = ?",
                    (verdict.title, row_id),
                )
            logger.info(
                "claude_title_baseline_recorded"
                if verdict.action == TITLE_BASELINE_RECORDED
                else "claude_branch_title_kept_name",
                session_id=session_id,
                row_id=row_id,
                note="visible title untouched; see claude_title_sync docstring",
            )
            _follow_live_rename(session_id, verdict, current_title)
            return _with_retry(
                TitleSyncResult(
                    SYNC_RAN,
                    action=verdict.action,
                    title=verdict.title,
                    detail=verdict.detail,
                ),
                effective_title=current_title,
                effective_claude_title=verdict.title,
            )

        if verdict.action == TITLE_APPLIED:
            from src.core.db import transaction

            with transaction(conn):
                if verdict.writes_visible_title:
                    conn.execute(
                        "UPDATE sessions SET title = ?, claude_title = ? "
                        "WHERE id = ?",
                        (verdict.title, verdict.title, row_id),
                    )
                else:
                    conn.execute(
                        "UPDATE sessions SET claude_title = ? WHERE id = ?",
                        (verdict.title, row_id),
                    )
            logger.info(
                "claude_title_synced",
                session_id=session_id,
                row_id=row_id,
                moved_visible_title=verdict.writes_visible_title,
            )
            _follow_live_rename(session_id, verdict, current_title)
            return _with_retry(
                TitleSyncResult(
                    SYNC_RAN,
                    action=verdict.action,
                    title=verdict.title,
                    broadcast_title=(
                        verdict.title if verdict.writes_visible_title else None
                    ),
                    detail=verdict.detail,
                ),
                effective_title=(
                    verdict.title if verdict.writes_visible_title else current_title
                ),
                effective_claude_title=verdict.title,
            )

        return _with_retry(
            TitleSyncResult(
                SYNC_RAN, action=verdict.action, detail=verdict.detail
            ),
            effective_title=current_title,
            effective_claude_title=claude_title,
        )
    except DatastoreNotWritable:
        return TitleSyncResult(
            SYNC_UNAVAILABLE,
            detail="the datastore could not be opened for writing",
        )
    except sqlite3.Error as exc:
        logger.debug(
            "claude_title_sync_db_failed", session_id=session_id, error=str(exc)
        )
        return TitleSyncResult(
            SYNC_UNAVAILABLE, detail=f"the datastore refused the read: {exc}"
        )
    except OSError as exc:
        logger.debug(
            "claude_title_sync_io_failed", session_id=session_id, error=str(exc)
        )
        return TitleSyncResult(
            SYNC_UNAVAILABLE, detail=f"the transcript could not be reached: {exc}"
        )
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
