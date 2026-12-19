
from __future__ import annotations

import pytest

from src.core.claude_title_sync import TITLE_BRANCH_KEPT
from src.core.claude_title_sync_apply import sync_claude_title
from src.core.session_titles import live_rename as lr
from tests.python.session_titles.test_branch_title_seam import FALLBACK, NAME, branch_transcript  # noqa: F401
from tests.test_claude_title_sync_apply import _FakeManager, _read, _row, db  # noqa: F401


@pytest.fixture
def queue(monkeypatch):
    fresh = lr.LiveRenameQueue()
    monkeypatch.setattr(lr, "LIVE_RENAMES", fresh)
    return fresh


def test_a_kept_branch_title_queues_the_session_name_for_the_running_claude(db, branch_transcript, queue):
    row_id = _row(db, title=NAME, claude_title=NAME)
    branch_transcript(FALLBACK, derived_from=True)

    result = sync_claude_title(_FakeManager(db), "ses_test")

    assert result.action == TITLE_BRANCH_KEPT
    assert queue.pending_for("ses_test").name == NAME
    assert _read(db, row_id) == (NAME, FALLBACK)


def test_the_name_claude_writes_back_after_delivery_is_not_an_echo(db, branch_transcript, queue):
    row_id = _row(db, title=NAME, claude_title=FALLBACK)
    branch_transcript(FALLBACK, NAME, derived_from=True)

    first = sync_claude_title(_FakeManager(db), "ses_test")
    second = sync_claude_title(_FakeManager(db), "ses_test")

    assert first.broadcast_title is None and second.broadcast_title is None
    assert queue.pending_for("ses_test") is None
    assert _read(db, row_id) == (NAME, NAME)
