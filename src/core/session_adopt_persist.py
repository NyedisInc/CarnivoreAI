
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional

import structlog

from src.core.db_models import (
    SESSION_LIFECYCLE_RUNNING,
    SESSION_ORIGIN_OBSERVED,
)
from src.core.session_adopt_dead_gate import PERSIST_PANE_DEAD, check_dead_husk
from src.core.session_identity import (
    ADOPT_CLAIMED,
    claim_instance,
)
from src.core.session_project_binding import (
    BINDING_MATCHED,
    BINDING_MATCHED_CANONICAL,
    columns_to_write,
    resolve_project_binding,
)
from src.core.session_store import get_instance
from src.core.sessions.adopt_confirm import NOT_CONFIRMED
from src.core.sessions.adopt_takeover import take_over_for_adoption
from src.core.sessions.project_placement import keep_checkout_project
from src.core.tmux_listing import TmuxListing

if TYPE_CHECKING:
    from src.core.claude_session_correlate_ladder import LadderResult

logger = structlog.get_logger()

ADOPT_LIFECYCLE_SOURCE = "adopt"

PERSIST_SESSION_GONE = "session_gone"

PERSIST_LISTING_UNAVAILABLE = "listing_unavailable"

PERSIST_REFUSED = "refused"


class AdoptTargetGoneError(RuntimeError):
    pass


@dataclass(frozen=True)
class AdoptPersistResult:

    outcome: str
    session_uuid: Optional[str] = None
    working_dir: Optional[str] = None
    project_id: Optional[int] = None
    project_attribution: Optional[str] = None
    epoch: Optional[int] = None
    detail: Optional[str] = None
    taken_over_from: Optional[str] = None

    @property
    def persisted(self) -> bool:
        return self.outcome == ADOPT_CLAIMED


def find_live_instance(
    listing: TmuxListing, name: str
) -> Optional[Dict[str, Any]]:
    for row in listing.sessions:
        if isinstance(row, dict) and row.get("name") == name:
            return row
    return None


def persist_adoption(
    conn: sqlite3.Connection,
    *,
    socket: str,
    name: str,
    listing: TmuxListing,
    working_dir_probe: Optional[Callable[[str], Optional[str]]] = None,
    pane_pid_probe: Optional[Callable[[str], Optional[int]]] = None,
    pane_dead_probe: Optional[Callable[[str], Optional[bool]]] = None,
    now: Optional[str] = None,
    correlate: bool = True,
    correlation: Optional["LadderResult"] = None,
    takeover_refusal: Optional[str] = NOT_CONFIRMED,
) -> AdoptPersistResult:
    from src.core.session_identity import record_instance

    if not listing.ok:
        logger.warning(
            "adopt_persist_listing_unavailable",
            tmux_name=name,
            listing_reason=listing.reason,
            note=(
                "CANNOT DETERMINE whether this instance is live, so "
                "nothing is recorded and nothing is claimed. This is not "
                "the same as the session being gone"
            ),
        )
        return AdoptPersistResult(
            outcome=PERSIST_LISTING_UNAVAILABLE,
            detail=(
                "could not ask tmux whether that session is still there "
                f"({listing.reason or 'probe_error'})"
            ),
        )

    live = find_live_instance(listing, name)
    if live is None:
        logger.warning(
            "adopt_persist_session_gone",
            tmux_name=name,
            tmux_socket=socket,
            note=(
                "the listing RAN and does not contain this name, so the "
                "session died between the client's listing and its "
                "adopt. No row is marked adopted"
            ),
        )
        return AdoptPersistResult(
            outcome=PERSIST_SESSION_GONE,
            detail="that session is no longer there",
        )

    try:
        epoch = int(live.get("created_at_epoch"))
    except (TypeError, ValueError):
        logger.warning(
            "adopt_persist_epoch_unreadable",
            tmux_name=name,
            raw_epoch=live.get("created_at_epoch"),
        )
        return AdoptPersistResult(
            outcome=PERSIST_LISTING_UNAVAILABLE,
            detail="that session reported no usable creation time",
        )

    working_dir = live.get("working_dir")
    if working_dir is None and working_dir_probe is not None:
        working_dir = working_dir_probe(name)
    stored = get_instance(conn, socket=socket, name=name, epoch=epoch) or {}
    if check_dead_husk(
        name=name,
        socket=socket,
        epoch=epoch,
        stored_row=stored,
        pane_dead_probe=pane_dead_probe,
    ):
        return AdoptPersistResult(
            outcome=PERSIST_PANE_DEAD,
            epoch=epoch,
            detail="that session's process has exited",
        )
    if correlate and correlation is None:
        correlation = measure_claude_correlation(
            name=name, socket=socket, epoch=epoch, working_dir=working_dir,
            pane_pid=pane_pid_probe(name) if pane_pid_probe is not None else None,
        )
    previous_name: Optional[str] = None
    if not stored and correlation is not None:
        stored, previous_name = take_over_for_adoption(
            conn, socket=socket, name=name, epoch=epoch, live=live,
            listing=listing, correlation=correlation, working_dir=working_dir,
            lifecycle_source=ADOPT_LIFECYCLE_SOURCE, confirm_refusal=takeover_refusal, now=now,
        )
    stored_project_id = stored.get("project_id")
    binding = resolve_project_binding(
        conn,
        working_dir,
        stored_project_id=stored_project_id,
        allow_create=False,
        now=now,
    )
    if binding.rule in (BINDING_MATCHED, BINDING_MATCHED_CANONICAL) and keep_checkout_project(
        conn, working_dir, stored.get("working_dir"), stored_project_id, binding.project_id,
    ):
        project_id, attribution = None, None
    else:
        project_id, attribution = columns_to_write(binding, stored_project_id)

    sighting = record_instance(
        conn,
        socket=socket,
        name=name,
        epoch=epoch,
        origin=SESSION_ORIGIN_OBSERVED,
        lifecycle=SESSION_LIFECYCLE_RUNNING,
        lifecycle_source=ADOPT_LIFECYCLE_SOURCE,
        session_id=live.get("tmux_session_id"),
        now=now,
        working_dir=working_dir,
        project_id=project_id,
        project_attribution=attribution,
    )
    if sighting.refused:
        logger.warning(
            "adopt_persist_sighting_refused",
            tmux_name=name,
            tmux_socket=socket,
            tmux_created_epoch=epoch,
            outcome=sighting.outcome,
            detail=sighting.detail,
        )
        return AdoptPersistResult(
            outcome=PERSIST_REFUSED,
            epoch=epoch,
            detail=sighting.detail or "that tmux name refers to a different session",
        )

    claim = claim_instance(
        conn,
        socket=socket,
        name=name,
        epoch=epoch,
        now=now,
        project_id=project_id,
        project_attribution=attribution,
        working_dir=working_dir,
    )
    if not claim.claimed:
        return AdoptPersistResult(
            outcome=claim.outcome,
            session_uuid=claim.session_uuid,
            epoch=epoch,
            detail=claim.detail,
        )

    if correlate and correlation is not None:
        bind_claude_correlation(conn, correlation, socket=socket, name=name, epoch=epoch, now=now)

    logger.info(
        "adopt_persisted",
        tmux_name=name,
        tmux_socket=socket,
        tmux_created_epoch=epoch,
        session_uuid=claim.session_uuid,
        project_attribution=attribution,
        project_binding_rule=binding.rule,
        note="origin='adopted' is written once and never recomputed",
    )
    return AdoptPersistResult(
        outcome=ADOPT_CLAIMED,
        session_uuid=claim.session_uuid,
        working_dir=working_dir,
        project_id=binding.project_id,
        project_attribution=binding.attribution,
        epoch=epoch,
        taken_over_from=previous_name if previous_name and previous_name != name else None,
    )


def measure_claude_correlation(
    *,
    name: str,
    socket: str,
    epoch: int,
    working_dir: Optional[str],
    pane_pid: Optional[int],
) -> Optional["LadderResult"]:
    try:
        from src.core.claude_session_correlate_ladder import correlate_adopted_session_ladder

        ladder = correlate_adopted_session_ladder(
            pane_pid=pane_pid, working_dir=working_dir, tmux_created_epoch=epoch
        )
        if not ladder.matched:
            logger.info(
                "adopt_claude_uuid_not_correlated",
                tmux_name=name,
                outcome=ladder.outcome,
                detail=ladder.detail,
            )
            return None
        return ladder
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "adopt_claude_uuid_correlate_failed",
            tmux_name=name,
            tmux_socket=socket,
            error=str(exc),
        )
        return None


def bind_claude_correlation(
    conn: sqlite3.Connection,
    ladder: "LadderResult",
    *,
    socket: str,
    name: str,
    epoch: int,
    now: Optional[str],
) -> None:
    try:
        from src.core.claude_session_correlate_ladder import LADDER_METHOD_PANE_ARGV
        from src.core.db_models import (
            SESSION_CLAUDE_UUID_SOURCE_CORRELATED,
            SESSION_CLAUDE_UUID_SOURCE_CORRELATED_ARGV,
        )
        from src.core.session_claude_correlate_bind import bind_correlated_uuid

        source = (
            SESSION_CLAUDE_UUID_SOURCE_CORRELATED_ARGV
            if ladder.method == LADDER_METHOD_PANE_ARGV
            else SESSION_CLAUDE_UUID_SOURCE_CORRELATED
        )
        bind = bind_correlated_uuid(
            conn,
            socket=socket,
            name=name,
            epoch=epoch,
            claude_uuid=ladder.claude_session_uuid or "",
            source=source,
            now=now,
        )
        if bind.wrote:
            logger.info(
                "adopt_claude_uuid_correlated",
                tmux_name=name,
                claude_session_uuid=ladder.claude_session_uuid,
                method=ladder.method,
                transcript_path=ladder.transcript_path,
            )
        else:
            logger.info(
                "adopt_claude_uuid_bind_skipped",
                tmux_name=name,
                outcome=bind.outcome,
                detail=bind.detail,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "adopt_claude_uuid_correlate_failed",
            tmux_name=name,
            tmux_socket=socket,
            error=str(exc),
        )


def correlate_after_commit(
    conn: sqlite3.Connection,
    result: AdoptPersistResult,
    *,
    socket: str,
    name: str,
    pane_pid: Optional[int],
    now: Optional[str] = None,
    ladder: Optional["LadderResult"] = None,
) -> None:
    if result.outcome != ADOPT_CLAIMED or result.epoch is None:
        return
    if ladder is None:
        ladder = measure_claude_correlation(
            name=name, socket=socket, epoch=result.epoch, working_dir=result.working_dir, pane_pid=pane_pid
        )
    if ladder is None:
        return
    from src.core.db import transaction

    try:
        with transaction(conn):
            bind_claude_correlation(conn, ladder, socket=socket, name=name, epoch=result.epoch, now=now)
    except sqlite3.Error as exc:
        logger.warning("adopt_claude_uuid_correlate_failed", tmux_name=name, tmux_socket=socket, error=str(exc))
