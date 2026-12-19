
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.core.bookmarks.errors import SessionNotFound, TranscriptUnavailable
from src.core.session_chat.live import FeedUnavailable, TimelineFeed

SESSION = "11111111-1111-1111-1111-111111111111"
CONV = "22222222-2222-2222-2222-222222222222"


def _feed(locate) -> TimelineFeed:
    return TimelineFeed(read_row=lambda _uuid: SimpleNamespace(claude_session_uuid=CONV, working_dir="/work"), locate=locate)


def _missing(_conv: str, _folder: str) -> str:
    raise TranscriptUnavailable("this conversation's transcript is not on this computer")


def test_a_named_conversation_with_no_file_yet_marks_the_empty_start() -> None:
    mark = _feed(_missing).mark(SESSION)
    assert (mark.conv, mark.offset, mark.serial) == (CONV, 0, None)


def test_a_session_row_that_cannot_be_read_is_still_unavailable() -> None:
    def no_row(_uuid: str) -> None:
        raise SessionNotFound("no session with that id")

    with pytest.raises(FeedUnavailable):
        TimelineFeed(read_row=no_row, locate=_missing).mark(SESSION)
