
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import List, Optional, Tuple

import pytest

from src.core.attention.evidence import STATE_BUSY, STATE_DONE_IDLE, STATE_NEEDS_USER
from src.core.claude_title_sync import TITLE_APPLIED, TITLE_BRANCH_KEPT, TITLE_UNCHANGED
from src.core.session_titles import live_rename as lr
from src.core.session_titles import live_rename_delivery as ld
from src.core.session_titles.live_rename_sync import follow_sync_verdict
from src.core.session_titles.live_rename_wiring import ROUTE_LIVE, route_rename

RULE = "─" * 40
MARK = "❯ "
FOOTER = "  ? for shortcuts"


def _screen(*rows: str) -> str:
    return "\n".join(["● earlier output", "", RULE, *rows, RULE, FOOTER])


EMPTY = _screen(MARK)
EMPTY_WITH_HINT = _screen(MARK + "\x1b[2mTry \"fix lint errors\"\x1b[0m")
DRAFT = _screen(MARK + "half a thought the owner left here")


class _Pane:

    def __init__(self, capture: Optional[str]) -> None:
        self.capture_text = capture
        self.sent: List[Tuple[str, str]] = []
        self.refuse: Optional[str] = None
        self.fail: Optional[str] = None
        self.during_send = None

    async def capture(self, session_id: str) -> Optional[str]:
        return self.capture_text

    async def send(self, session_id: str, text: str) -> None:
        if self.refuse:
            raise lr.LiveRenameNotReady(self.refuse)
        if self.fail:
            raise lr.LiveRenameFailed(self.fail)
        if self.during_send is not None:
            self.during_send()
        self.sent.append((session_id, text))


def _attempt(queue: lr.LiveRenameQueue, pane: _Pane, *, state: str = STATE_DONE_IDLE, family: str = "claude",
             now: float = 1000.0) -> str:
    deliverer = ld.LiveRenameDeliverer(queue, pane.capture, pane.send)
    return asyncio.run(deliverer.attempt("ses_1", state=state, family=family, now=now))



@pytest.mark.parametrize("capture", [EMPTY, EMPTY_WITH_HINT, _screen("❯ ")])
def test_an_empty_box_reads_empty(capture):
    assert lr.prompt_box_state(capture) == lr.BOX_EMPTY


@pytest.mark.parametrize("capture", [DRAFT, _screen(MARK + "first line", "  second line"),
                                     _screen(MARK + "Try \"fix lint errors\"")])
def test_a_draft_reads_draft(capture):
    assert lr.prompt_box_state(capture) == lr.BOX_DRAFT


@pytest.mark.parametrize("capture", [None, "", "● just output\n$ ", _screen("! "), _screen("", ""),
                                     "\n".join([RULE, "Do you want to proceed?", RULE])])
def test_an_unreadable_box_is_not_empty(capture):
    assert lr.prompt_box_state(capture) == lr.BOX_UNREAD



def test_idle_and_empty_types_the_rename_once():
    queue, pane = lr.LiveRenameQueue(), _Pane(EMPTY)
    queue.queue("ses_1", "Media Compression", source=lr.SOURCE_BROWSER, now=1000.0)

    assert _attempt(queue, pane) == ld.OUTCOME_DELIVERED
    assert pane.sent == [("ses_1", "/rename Media Compression")]
    assert queue.pending_for("ses_1") is None


@pytest.mark.parametrize("state", [STATE_BUSY, STATE_NEEDS_USER, "unknown"])
def test_not_idle_types_nothing_and_keeps_it_pending(state):
    queue, pane = lr.LiveRenameQueue(), _Pane(EMPTY)
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)

    assert _attempt(queue, pane, state=state) == ld.OUTCOME_NOT_IDLE
    assert pane.sent == [] and queue.pending_for("ses_1") is not None


@pytest.mark.parametrize("capture,outcome", [(DRAFT, ld.OUTCOME_BOX_DRAFT), (None, ld.OUTCOME_BOX_UNREAD)])
def test_a_draft_or_unread_box_types_nothing(capture, outcome):
    queue, pane = lr.LiveRenameQueue(), _Pane(capture)
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)

    assert _attempt(queue, pane) == outcome
    assert pane.sent == [] and queue.pending_for("ses_1") is not None


def test_a_codex_session_is_never_typed_into():
    queue, pane = lr.LiveRenameQueue(), _Pane(EMPTY)
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)

    assert _attempt(queue, pane, family="codex") == ld.OUTCOME_NOT_CLAUDE
    assert pane.sent == [] and queue.pending_for("ses_1") is None



def test_pending_then_delivered_on_a_later_pass():
    queue, pane = lr.LiveRenameQueue(), _Pane(DRAFT)
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)
    assert _attempt(queue, pane, now=1000.0) == ld.OUTCOME_BOX_DRAFT

    pane.capture_text = EMPTY
    assert _attempt(queue, pane, now=1002.0) == ld.OUTCOME_NOT_DUE
    assert _attempt(queue, pane, now=1000.0 + lr.MIN_ATTEMPT_INTERVAL_SECONDS) == ld.OUTCOME_DELIVERED
    assert pane.sent == [("ses_1", "/rename Spike")]


def test_a_refused_send_stays_pending_and_a_failed_one_is_dropped():
    queue, pane = lr.LiveRenameQueue(), _Pane(EMPTY)
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)
    pane.refuse = "input_box_busy"
    assert _attempt(queue, pane, now=1000.0) == ld.OUTCOME_REFUSED
    assert queue.pending_for("ses_1") is not None

    pane.refuse, pane.fail = None, "returned_to_box"
    assert _attempt(queue, pane, now=1000.0 + lr.MIN_ATTEMPT_INTERVAL_SECONDS) == ld.OUTCOME_FAILED
    assert queue.pending_for("ses_1") is None


def test_a_newer_rename_supersedes_the_pending_one():
    queue, pane = lr.LiveRenameQueue(), _Pane(EMPTY)
    queue.queue("ses_1", "First", source=lr.SOURCE_BROWSER, now=1000.0)
    queue.queue("ses_1", "Second", source=lr.SOURCE_BROWSER, now=1001.0)

    assert _attempt(queue, pane, now=1002.0) == ld.OUTCOME_DELIVERED
    assert pane.sent == [("ses_1", "/rename Second")]


def test_a_rename_queued_during_a_delivery_survives_it():
    queue, pane = lr.LiveRenameQueue(), _Pane(EMPTY)
    queue.queue("ses_1", "First", source=lr.SOURCE_BROWSER, now=1000.0)
    pane.during_send = lambda: queue.queue("ses_1", "Second", source=lr.SOURCE_BROWSER, now=1000.5)

    assert _attempt(queue, pane, now=1000.0) == ld.OUTCOME_DELIVERED
    assert queue.pending_for("ses_1").name == "Second"


def test_a_pending_rename_expires_after_a_day():
    queue, pane = lr.LiveRenameQueue(), _Pane(EMPTY)
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)

    assert _attempt(queue, pane, now=1000.0 + lr.PENDING_TTL_SECONDS + 1) == ld.OUTCOME_NOT_DUE
    assert pane.sent == [] and queue.pending_for("ses_1") is None



def test_the_name_is_sanitized():
    assert lr.rename_command("Spike\nrm -rf /\r\x1b[2J ") == "/rename Spike rm -rf /  [2J"
    assert len(lr.sanitize_rename_name("x" * 500)) == lr.LIVE_RENAME_MAX_CHARS
    with pytest.raises(lr.LiveRenameRefusedName):
        lr.sanitize_rename_name("\n\t\x07")



class _Manager:

    def __init__(self, *, live: bool, family: Optional[str] = "claude") -> None:
        self.session = SimpleNamespace(agent_type=family, tmux_session="cloude_x")
        self.backend = object() if live else None
        self.pushed: List[str] = []

    def get_session(self, session_id: str) -> Optional[SimpleNamespace]:
        return self.session if session_id == "ses_1" else None

    def get_backend(self, session_id: str) -> Optional[object]:
        return self.backend if session_id == "ses_1" else None

    def push(self, session_id: str, tmux_name: str, label: str) -> str:
        self.pushed.append(label)
        return "sent"


def test_a_live_claude_pane_gets_a_pending_live_rename_not_the_transcript_push():
    queue, manager = lr.LiveRenameQueue(), _Manager(live=True)

    assert route_rename(manager, manager.push, "ses_1", "cloude_x", "Spike", wrappers=[], queue=queue) == ROUTE_LIVE
    assert queue.pending_for("ses_1").name == "Spike" and manager.pushed == []


@pytest.mark.parametrize("live,family", [(False, "claude"), (True, "codex")])
def test_asleep_or_not_claude_falls_back_to_the_transcript_push(live, family):
    queue, manager = lr.LiveRenameQueue(), _Manager(live=live, family=family)

    assert route_rename(manager, manager.push, "ses_1", "cloude_x", "Spike", wrappers=[], queue=queue) == "sent"
    assert manager.pushed == ["Spike"] and queue.pending_for("ses_1") is None



def test_a_kept_branch_title_queues_a_live_rename_to_the_kept_name():
    queue = lr.LiveRenameQueue()

    assert follow_sync_verdict(queue, "ses_1", action=TITLE_BRANCH_KEPT, current_title="Agent - PA",
                                  writes_visible_title=False) == "queued"
    assert queue.pending_for("ses_1").source == lr.SOURCE_BRANCH_KEPT


@pytest.mark.parametrize("action", [TITLE_APPLIED, TITLE_UNCHANGED])
def test_the_name_written_back_after_a_delivery_queues_nothing(action):
    queue = lr.LiveRenameQueue()

    assert follow_sync_verdict(queue, "ses_1", action=action, current_title="Spike",
                                  writes_visible_title=False) is None
    assert queue.pending_for("ses_1") is None


def test_a_rename_typed_inside_claude_drops_the_older_pending_one():
    queue = lr.LiveRenameQueue()
    queue.queue("ses_1", "Browser Name", source=lr.SOURCE_BROWSER)

    assert follow_sync_verdict(queue, "ses_1", action=TITLE_APPLIED, current_title="Browser Name",
                                  writes_visible_title=True) == "dropped"
    assert queue.pending_for("ses_1") is None
