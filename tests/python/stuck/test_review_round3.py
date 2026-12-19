
from __future__ import annotations

import fcntl
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core.stuck import constants as C
from src.core.stuck.expected_store import ExpectedStore, _still_damaged
from src.core.stuck.model import StuckItem
from src.core.stuck.notice import make_stuck_notice_raiser
from src.core.subagents.stall import StalledAgent
from src.core.subagents.stall_notice import make_stall_notice_raiser
from src.models import Toast

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
PAGE = 4096


def shell(n: int) -> StuckItem:
    text = "cmd %d " % n + "z" * 60
    return StuckItem(C.KIND_LONG_SHELL, NOW, text, (n,), "s%d" % n, text)


def filled(path: Path, count: int) -> ExpectedStore:
    store = ExpectedStore(path)
    for n in range(count):
        store.mark("u", shell(n), NOW)
    return store


def kept(folder: Path) -> List[Path]:
    return [p for p in folder.iterdir() if C.EXPECTED_DAMAGED_SUFFIX in p.name]


def smash(path: Path, page: int) -> None:
    raw = bytearray(path.read_bytes())
    start = (page - 1) * PAGE + (100 if page == 1 else 0)
    raw[start:start + 3900] = b"\xff" * 3900
    path.write_bytes(raw)


def table_and_index_pages(path: Path) -> dict:
    with sqlite3.connect(path) as conn:
        return {name: root for name, root in conn.execute("SELECT name, rootpage FROM sqlite_master WHERE type IN ('table','index')")}


def test_a_damaged_table_page_is_seen_as_damaged_and_the_next_mark_works(tmp_path: Path):
    path = tmp_path / "e.db"
    filled(path, 40)
    roots = table_and_index_pages(path)
    smash(path, roots["stuck_expected"])
    assert _still_damaged(path)
    fresh = ExpectedStore(path)
    fresh.mark("u", shell(99), NOW)
    assert set(fresh.marks_for("u") or {}) == {shell(99).key} and len(kept(tmp_path)) == 1


def test_a_damaged_index_page_is_seen_as_damaged(tmp_path: Path):
    path = tmp_path / "e.db"
    filled(path, 40)
    roots = table_and_index_pages(path)
    smash(path, roots["sqlite_autoindex_stuck_expected_1"])
    assert _still_damaged(path)


def test_every_page_of_a_several_page_file_recovers_and_a_healthy_file_is_never_set_aside(tmp_path: Path):
    healthy = tmp_path / "h.db"
    filled(healthy, 40)
    assert not _still_damaged(healthy)
    ExpectedStore(healthy).mark("u", shell(5), NOW)
    assert not kept(tmp_path)
    pages = healthy.stat().st_size // PAGE
    assert pages >= 4
    for page in range(1, pages + 1):
        path = tmp_path / ("p%d.db" % page)
        filled(path, 40)
        smash(path, page)
        store = ExpectedStore(path)
        try:
            store.mark("u", shell(99), NOW)
        except Exception as exc:  # noqa: BLE001
            pytest.fail("page %d: the mark was refused: %r" % (page, exc))
        assert shell(99).key in (ExpectedStore(path).marks_for("u") or {}), "page %d" % page


def test_a_damaged_file_with_the_lock_held_elsewhere_is_not_waited_for_on_the_loop(tmp_path: Path):
    path = tmp_path / "e.db"
    path.write_bytes(b"garbage garbage " * 300)
    holder = os.open(tmp_path / "e.db.lock", os.O_RDWR | os.O_CREAT)
    fcntl.flock(holder, fcntl.LOCK_EX)
    clock = [0.0]
    store = ExpectedStore(path, clock=lambda: clock[0])
    try:
        started = time.perf_counter()
        assert store.marks_for("u") is None
        assert time.perf_counter() - started < C.EXPECTED_BUSY_SECONDS / 4
        clock[0] = C.EXPECTED_BUSY_RETRY_SECONDS + 0.1
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        os.close(holder)
    assert store.marks_for("u") == {} and len(kept(tmp_path)) == 1


class _Policy:
    suppresses = False


class _Manager:
    def __init__(self) -> None:
        self._notification_policy_store = object()
        self.toasts: List[dict] = []

    def notification_policy_stamp(self, session_id: str) -> _Policy:
        return _Policy()

    def record_toast(self, **kw: Any) -> Toast:
        self.toasts.append(kw)
        return Toast(id="t%d" % len(self.toasts), session_id=kw["session_id"], kind=kw["kind"], title=kw["title"], body=kw["body"],
                     created_at=datetime.now(timezone.utc))


def test_a_marked_stalled_agent_does_not_toast_while_the_marks_are_unreadable_and_toasts_if_they_stay_so():
    agent = StalledAgent("a1", "listener", NOW, 1200)
    manager, state, clock = _Manager(), {"answer": None}, [0.0]
    raiser = make_stall_notice_raiser(manager, None, lambda *_a: None, lambda sid, a: state["answer"], clock=lambda: clock[0])
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, [agent])
    clock[0] = 10.0
    raiser(target, [agent])
    assert manager.toasts == []
    state["answer"] = True
    raiser(target, [agent])
    assert manager.toasts == []
    other = StalledAgent("a2", "other", NOW, 1200)
    state["answer"] = None
    raiser(target, [agent, other])
    clock[0] = 10.0 + C.EXPECTED_HOLD_SECONDS + 1
    raiser(target, [agent, other])
    assert len(manager.toasts) == 1


def obs(items) -> Any:
    return SimpleNamespace(evidence=SimpleNamespace(stuck=items))


def test_twenty_five_shells_cannot_hide_a_frozen_pane_and_the_cap_leftovers_come_on_a_later_pass():
    manager = _Manager()
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: True)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, obs(()))
    shells = tuple(shell(n) for n in range(25))
    frozen = StuckItem(C.KIND_FROZEN_PANE, NOW, "the screen has not changed", (), "frozen", "frozen-digest")
    items = shells + (frozen,)
    raiser(target, obs(items))
    assert len(manager.toasts) == C.MAX_ITEMS
    assert any("looks frozen" in t["title"] for t in manager.toasts)
    raiser(target, obs(items))
    assert len(manager.toasts) == 26
    raiser(target, obs(items))
    assert len(manager.toasts) == 26
