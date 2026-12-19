
from __future__ import annotations

import asyncio
from typing import List, Optional, Tuple

import pytest

from src.core.attention.evidence import STATE_DONE_IDLE
from src.core.claude_title_sync_apply import sync_claude_title
from src.core.session_titles import live_rename as lr
from src.core.session_titles import live_rename_delivery as ld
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
EMPTY_BOX = "\n".join(["● earlier output", "─" * 40, "❯ ", "─" * 40, "  ? for shortcuts"])


@pytest.fixture
def queue(monkeypatch) -> lr.LiveRenameQueue:
    fresh = lr.LiveRenameQueue()
    monkeypatch.setattr(lr, "LIVE_RENAMES", fresh)
    return fresh


def _titles(conn, row_id: int) -> Tuple[Optional[str], Optional[str]]:
    got = conn.execute("SELECT title, claude_title FROM sessions WHERE id = ?", (row_id,)).fetchone()
    return (got["title"], got["claude_title"])


def _rename_in_carnivore(conn, row_id: int, queue: lr.LiveRenameQueue, name: str) -> None:
    conn.execute("UPDATE sessions SET title = ? WHERE id = ?", (name, row_id))
    conn.commit()
    queue.queue(SESSION, name, source=lr.SOURCE_BROWSER)


class _Pane:

    def __init__(self) -> None:
        self.sent: List[str] = []

    async def capture(self, session_id: str) -> Optional[str]:
        return EMPTY_BOX

    async def send(self, session_id: str, text: str) -> None:
        self.sent.append(text)


def _deliver(queue: lr.LiveRenameQueue, pane: _Pane, now: float) -> str:
    deliverer = ld.LiveRenameDeliverer(queue, pane.capture, pane.send)
    return asyncio.run(deliverer.attempt(SESSION, state=STATE_DONE_IDLE, family="claude", now=now))


def test_a_pending_live_rename_holds_the_retry_push_and_the_old_name_never_reverts_it(
        db, transcript, spawns, queue, tmp_path):
    manager = _FakeManager(db, tmp_path)
    row_id = _row(db, title="A", claude_title="A")
    transcript("A")
    sync_claude_title(manager, SESSION)

    _rename_in_carnivore(db, row_id, queue, "B")
    transcript("A", "A")
    held = sync_claude_title(manager, SESSION)

    assert spawns == [], "the retry pushed with claude -p while a live rename was pending"
    assert held.retry.verdict != "push" and held.retry.attempts_spent == 0
    assert _titles(db, row_id) == ("B", "A") and queue.pending_for(SESSION).name == "B"

    transcript("A", "A", "B")
    sync_claude_title(manager, SESSION)
    assert _titles(db, row_id) == ("B", "B") and queue.pending_for(SESSION) is None


def test_a_live_rename_expired_on_a_running_claude_is_requeued_by_the_retry(db, transcript, spawns, queue, tmp_path):
    manager = live_claude_manager(db, tmp_path)
    row_id = _row(db, title="A", claude_title="A")
    transcript("A")
    sync_claude_title(manager, SESSION)
    _rename_in_carnivore(db, row_id, queue, "B")
    transcript("A", "A")
    sync_claude_title(manager, SESSION)

    queue.expire(SESSION, now=lr.PENDING_TTL_SECONDS * 10 + 1e10)
    transcript("A", "A", "A")
    sync_claude_title(manager, SESSION)

    assert spawns == [] and queue.pending_for(SESSION).source == lr.SOURCE_RETRY
    assert _titles(db, row_id) == ("B", "A")


def test_the_name_carnivore_typed_is_its_own_echo_and_keeps_a_newer_pending_rename(db, transcript, queue, tmp_path):
    manager = _FakeManager(db, tmp_path)
    row_id = _row(db, title="A", claude_title="A")
    transcript("A")
    sync_claude_title(manager, SESSION)

    _rename_in_carnivore(db, row_id, queue, "B")
    pane = _Pane()
    assert _deliver(queue, pane, now=1000.0) == ld.OUTCOME_DELIVERED
    _rename_in_carnivore(db, row_id, queue, "C")
    transcript("A", "B")
    result = sync_claude_title(manager, SESSION)

    assert _titles(db, row_id) == ("C", "B")
    assert result.broadcast_title is None
    assert queue.pending_for(SESSION).name == "C"
