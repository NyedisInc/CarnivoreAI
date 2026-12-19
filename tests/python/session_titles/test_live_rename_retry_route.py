
from __future__ import annotations

import asyncio
import time
from typing import List

import pytest

from src.core.attention.evidence import STATE_DONE_IDLE
from src.core.claude_title_sync_apply import sync_claude_title
from src.core.session_titles import live_rename as lr
from src.core.session_titles import live_rename_delivery as ld
from src.core.session_titles import live_rename_wiring as wiring
from tests.python.session_titles.conftest import live_claude_manager
from tests.test_claude_rename_retry_apply import (  # noqa: F401
    _FakeManager,
    _isolated_claude_registry,
    _row,
    db,
    spawns,
    transcript,
)

SESSION = "ses_test"
EMPTY_BOX = "\n".join(["● out", "─" * 40, "❯ ", "─" * 40, "  ? for shortcuts"])


@pytest.fixture
def queue(monkeypatch) -> lr.LiveRenameQueue:
    fresh = lr.LiveRenameQueue()
    monkeypatch.setattr(lr, "LIVE_RENAMES", fresh)
    return fresh


def _agreed_then_renamed(db, transcript, manager) -> int:
    row_id = _row(db, title="A", claude_title="A")
    transcript("A")
    sync_claude_title(manager, SESSION)
    db.execute("UPDATE sessions SET title = 'B' WHERE id = ?", (row_id,))
    db.commit()
    return row_id


def _attempt(queue: lr.LiveRenameQueue, send, now: float) -> str:
    async def capture(session_id: str) -> str:
        return EMPTY_BOX

    deliverer = ld.LiveRenameDeliverer(queue, capture, send)
    return asyncio.run(asyncio.wait_for(
        deliverer.attempt(SESSION, state=STATE_DONE_IDLE, family="claude", now=now), timeout=2.0))


def test_after_a_restart_the_retry_queues_a_live_rename_instead_of_pushing(db, transcript, spawns, queue, lead_rank,
                                                                          tmp_path):
    manager = live_claude_manager(db, tmp_path)
    _agreed_then_renamed(db, transcript, manager)

    transcript("A", "A")
    result = sync_claude_title(manager, SESSION)

    assert spawns == [], "the retry pushed claude -p into a running claude"
    assert queue.pending_for(SESSION).name == "B"
    assert result.retry.attempts_spent == 1


def test_a_split_after_a_drop_is_requeued_by_the_retry_and_delivered(db, transcript, spawns, queue, lead_rank,
                                                                    tmp_path):
    manager = live_claude_manager(db, tmp_path)
    _agreed_then_renamed(db, transcript, manager)
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, now=1000.0)

    async def returned(session_id: str, text: str) -> None:
        raise lr.LiveRenameFailed("returned_to_box")

    assert _attempt(queue, returned, now=1000.0) == ld.OUTCOME_FAILED
    transcript("A", "A")
    sync_claude_title(manager, SESSION)
    assert spawns == [] and queue.pending_for(SESSION) is None, "re-queued while B may still be landing"

    queue.note_typed(SESSION, "B", now=time.time() - lr.ECHO_TTL_SECONDS - 1)
    sync_claude_title(manager, SESSION)
    assert spawns == [] and queue.pending_for(SESSION) is not None
    sent: List[str] = []

    async def typed(session_id: str, text: str) -> None:
        sent.append(text)

    assert _attempt(queue, typed, now=2000.0) == ld.OUTCOME_DELIVERED
    assert sent == ["/rename B"]


def test_a_swarm_lead_is_neither_queued_nor_pushed(db, transcript, spawns, queue, lead_rank, tmp_path):
    lead_rank[0] = "project"
    manager = live_claude_manager(db, tmp_path)
    _agreed_then_renamed(db, transcript, manager)

    transcript("A", "A")
    result = sync_claude_title(manager, SESSION)

    assert spawns == [] and queue.pending_for(SESSION) is None
    assert result.retry.attempts_spent == 0


def test_a_timeout_before_the_write_keeps_the_rename_pending(monkeypatch):
    monkeypatch.setattr(ld, "DELIVERY_TIMEOUT_SECONDS", 0.05)
    queue = lr.LiveRenameQueue()
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, now=1000.0)

    async def waiting(session_id: str, text: str) -> None:
        await asyncio.sleep(30)

    assert _attempt(queue, waiting, now=1000.0) != ld.OUTCOME_FAILED
    assert queue.pending_for(SESSION).name == "B"


def test_a_rename_just_typed_is_not_queued_again_before_claude_records_it(db, transcript, spawns, queue, lead_rank,
                                                                          tmp_path):
    manager = live_claude_manager(db, tmp_path)
    _agreed_then_renamed(db, transcript, manager)
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER)

    async def typed(session_id: str, text: str) -> None:
        return None

    assert _attempt(queue, typed, now=time.time()) == ld.OUTCOME_DELIVERED
    transcript("A", "A")
    result = sync_claude_title(manager, SESSION)

    assert spawns == [] and queue.pending_for(SESSION) is None, "a just-typed rename was queued again"
    assert result.retry.attempts_spent == 0


def test_an_exhausted_live_routed_label_warns_once(queue, monkeypatch):
    warnings: List[dict] = []
    monkeypatch.setattr(wiring.logger, "warning", lambda event, **kw: warnings.append({"event": event, **kw}))
    queue.note_retry_routed(SESSION, "B")

    for _ in range(3):
        wiring.note_retry_exhausted(SESSION, "B", queue=queue)
    wiring.note_retry_exhausted(SESSION, "C", queue=queue)

    assert warnings == [{"event": "live_rename_retry_exhausted", "session_id": SESSION, "label": "B",
                         "note": "the retry's attempts are spent; the running claude keeps its old name"}]
