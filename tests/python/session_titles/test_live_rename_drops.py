
from __future__ import annotations

import asyncio
import time
import threading
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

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

_NO_WRAPPERS = SimpleNamespace(_wrappers_reader=lambda: [])


@pytest.fixture
def queue(monkeypatch) -> lr.LiveRenameQueue:
    fresh = lr.LiveRenameQueue()
    monkeypatch.setattr(lr, "LIVE_RENAMES", fresh)
    return fresh


class _Registry:

    def __init__(self, *, live: bool) -> None:
        self.record = SimpleNamespace(agent_type="claude", tmux_session="carnivore_lrdrops")
        self.live = live

    def get_session(self, session_id: str) -> Optional[Any]:
        return self.record

    def get_backend(self, session_id: str) -> Optional[Any]:
        return object() if self.live else None


def _titles(conn, row_id: int) -> Tuple[Optional[str], Optional[str]]:
    got = conn.execute("SELECT title, claude_title FROM sessions WHERE id = ?", (row_id,)).fetchone()
    return (got["title"], got["claude_title"])


def _set_title(conn, row_id: int, title: str) -> None:
    conn.execute("UPDATE sessions SET title = ? WHERE id = ?", (title, row_id))
    conn.commit()


def _attempt(queue: lr.LiveRenameQueue, send, now: float = 1000.0) -> str:
    async def capture(session_id: str) -> str:
        return EMPTY_BOX

    deliverer = ld.LiveRenameDeliverer(queue, capture, send)

    async def bounded() -> str:
        return await asyncio.wait_for(
            deliverer.attempt(SESSION, state=STATE_DONE_IDLE, family="claude", now=now), timeout=2.0)

    return asyncio.run(bounded())


def _observe(app: Any, queue: lr.LiveRenameQueue) -> None:
    async def run() -> None:
        before = set(wiring._TASKS)
        wiring.on_observation(app, SESSION, SimpleNamespace(
            verdict=SimpleNamespace(state=STATE_DONE_IDLE), stale=False,
            evidence=SimpleNamespace(agent_family="claude")), queue=queue)
        await asyncio.gather(*[task for task in wiring._TASKS if task not in before])

    asyncio.run(run())



def test_a_drop_while_claude_still_runs_pushes_nothing_and_the_old_name_never_reverts(
        db, transcript, spawns, queue, tmp_path):
    manager = live_claude_manager(db, tmp_path)
    row_id = _row(db, title="A", claude_title="A")
    transcript("A")
    sync_claude_title(manager, SESSION)

    _set_title(db, row_id, "B")
    pushed: List[str] = []
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, fallback=lambda: pushed.append("B"))

    async def returned(session_id: str, text: str) -> None:
        raise lr.LiveRenameFailed("returned_to_box")

    assert _attempt(queue, returned) == ld.OUTCOME_FAILED
    assert pushed == [], "pushed claude -p into a pane still running claude"

    queue.note_typed(SESSION, "B", now=time.time() - lr.ECHO_TTL_SECONDS - 1)
    transcript("A", "A")
    sync_claude_title(manager, SESSION)
    assert spawns == [], "the retry pushed claude -p into a pane still running claude"
    assert _titles(db, row_id) == ("B", "A")
    assert queue.pending_for(SESSION).source == lr.SOURCE_RETRY

    transcript("A", "A", "B")
    sync_claude_title(manager, SESSION)
    assert _titles(db, row_id) == ("B", "B") and queue.pending_for(SESSION) is None
    transcript("A", "A", "B", "A")
    sync_claude_title(manager, SESSION)
    assert _titles(db, row_id) == ("A", "A"), "a real rename inside claude after agreement must win"


def test_a_lead_shell_escape_refusal_is_a_running_claude_and_is_never_pushed():
    error = wiring.refusal_error("lead_shell_escape")
    assert isinstance(error, lr.LiveRenameUnreachable) and error.pane_runs_claude

    queue, pushed = lr.LiveRenameQueue(), []
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, now=1000.0, fallback=lambda: pushed.append("B"))

    async def escape(session_id: str, text: str) -> None:
        raise error

    assert _attempt(queue, escape) == ld.OUTCOME_UNREACHABLE
    assert pushed == [] and queue.pending_for(SESSION) is None


def test_an_expired_rename_on_a_running_claude_is_not_pushed():
    queue, pushed = lr.LiveRenameQueue(), []
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, now=1.0, fallback=lambda: pushed.append("B"))

    _observe(SimpleNamespace(services=SimpleNamespace(registry=_Registry(live=True), session_manager=_NO_WRAPPERS)), queue)

    assert queue.pending_for(SESSION) is None and pushed == []


@pytest.mark.parametrize("alive,expected", [(True, []), (False, ["B"])])
def test_removal_pushes_only_when_the_pane_is_gone(alive, expected):
    queue, pushed = lr.LiveRenameQueue(), []
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, fallback=lambda: pushed.append("B"))

    wiring.forget_session(SESSION, SimpleNamespace(is_alive=lambda: alive), queue=queue)

    assert pushed == expected and not queue.holds(SESSION)



def test_the_echo_ends_on_its_first_write_back_so_a_later_real_rename_to_that_name_wins(db, transcript, queue, tmp_path):
    manager = _FakeManager(db, tmp_path)
    row_id = _row(db, title="A", claude_title="A")
    transcript("A")
    sync_claude_title(manager, SESSION)
    _set_title(db, row_id, "B")
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER)

    async def typed(session_id: str, text: str) -> None:
        return None

    assert _attempt(queue, typed) == ld.OUTCOME_DELIVERED
    transcript("A", "B")
    sync_claude_title(manager, SESSION)

    db.execute("UPDATE sessions SET title = 'C', claude_title = 'C' WHERE id = ?", (row_id,))
    db.commit()
    transcript("A", "B", "C")
    sync_claude_title(manager, SESSION)
    transcript("A", "B", "C", "B")
    sync_claude_title(manager, SESSION)

    assert _titles(db, row_id) == ("B", "B")


def test_the_echo_expires():
    queue = lr.LiveRenameQueue()
    queue.note_typed(SESSION, "B", now=1000.0)

    assert queue.is_echo(SESSION, "B", now=1000.0 + 1)
    assert not queue.is_echo(SESSION, "B", now=1000.0 + lr.ECHO_TTL_SECONDS + 1)



def test_after_a_fallback_push_the_retry_holds_until_a_pass_sees_the_name(db, transcript, spawns, queue, tmp_path):
    manager = _FakeManager(db, tmp_path)
    row_id = _row(db, title="A", claude_title="A")
    transcript("A")
    sync_claude_title(manager, SESSION)
    _set_title(db, row_id, "B")
    pushed: List[str] = []
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, fallback=lambda: pushed.append("B"))

    _observe(SimpleNamespace(services=SimpleNamespace(registry=_Registry(live=False), session_manager=_NO_WRAPPERS)), queue)
    transcript("A", "A")
    sync_claude_title(manager, SESSION)

    assert pushed == ["B"] and spawns == [], "two claude -p pushes for one rename"
    transcript("A", "A", "B")
    sync_claude_title(manager, SESSION)
    assert not lr.LIVE_RENAMES.retry_push_pending(SESSION, "B")



def test_the_fallback_push_runs_off_the_event_loop():
    queue, threads = lr.LiveRenameQueue(), []
    registry = _Registry(live=True)

    def push(session_id: str, tmux_name: str, label: str) -> str:
        threads.append(threading.get_ident())
        return "sent"

    assert wiring.route_rename(registry, push, SESSION, "cloude_x", "B", wrappers=[], queue=queue) == wiring.ROUTE_LIVE
    registry.live = False
    loop_thread: Dict[str, int] = {}

    async def run() -> None:
        loop_thread["id"] = threading.get_ident()
        before = set(wiring._TASKS)
        wiring.on_observation(SimpleNamespace(services=SimpleNamespace(registry=registry, session_manager=_NO_WRAPPERS)), SESSION, SimpleNamespace(
            verdict=SimpleNamespace(state=STATE_DONE_IDLE), stale=False,
            evidence=SimpleNamespace(agent_family="claude")), queue=queue)
        await asyncio.gather(*[task for task in wiring._TASKS if task not in before])

    asyncio.run(run())

    assert len(threads) == 1 and threads[0] != loop_thread["id"]



def test_a_delivery_that_never_returns_is_dropped_as_failed(monkeypatch):
    monkeypatch.setattr(ld, "DELIVERY_TIMEOUT_SECONDS", 0.05)
    queue, pushed = lr.LiveRenameQueue(), []
    queue.queue(SESSION, "B", source=lr.SOURCE_BROWSER, now=1000.0, fallback=lambda: pushed.append("B"))

    async def stuck(session_id: str, text: str) -> None:
        ld.mark_write_started()
        await asyncio.sleep(30)

    assert _attempt(queue, stuck) == ld.OUTCOME_FAILED
    assert queue.pending_for(SESSION) is None and pushed == []
