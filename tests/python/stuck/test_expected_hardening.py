
from __future__ import annotations

import asyncio
import inspect
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth import require_auth
from src.api.peer_auth import require_peer_sessions
from src.api.stuck import routes as stuck_routes
from src.core.background_work.measured import ProcessSnapshot
from src.core.stuck import constants as C, detectors as D, expected, process_facts as P
from src.core.stuck.expected import split_items
from src.core.stuck.expected_store import ExpectedStore, ExpectedStoreError
from src.core.stuck.facts import ParkedFact, StalledFact, StuckInputs
from src.core.stuck.model import StuckItem
from src.core.stuck.pane_watch import PaneWatch

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def shell(text="listener --wait", pid=7, kind=C.KIND_LONG_SHELL, since=NOW) -> StuckItem:
    return StuckItem(kind, since, text, (pid,), "shell:%d:1" % pid, text)


def real_shell_item(command: str) -> StuckItem:
    wrapped = "/bin/zsh -c source /Users/u/.claude/shell-snapshots/s.sh && eval '%s' < /dev/null && pwd -P >| /tmp/c" % command.replace("'", "'\"'\"'")
    fields = {"ok": True, "parents": {10: 1, 20: 10}, "commands": {10: "claude", 20: wrapped}, "rows": None}
    snap = ProcessSnapshot(**{k: v for k, v in fields.items() if k in inspect.signature(ProcessSnapshot).parameters})
    io = P.ProcessIO(stdout_of=lambda p: "/private/tmp/claude-501/x/tasks/abc123.output", start_of=lambda p: NOW - 5 * HOUR,
                     mtime_of=lambda p: NOW - 4 * HOUR)
    shells = P.read_shells(10, snap, io=io, owner_of={}, monitors=[])
    return D.long_shells(StuckInputs(now=NOW, shells=shells))[0]


def test_two_shells_running_one_command_are_one_row_with_both_pids_and_the_earliest_start(tmp_path: Path):
    early, late = shell(pid=1, since=NOW - 2 * HOUR), shell(pid=2, since=NOW - HOUR)
    assert early.key == late.key
    split = split_items("u1", [late, early], store=ExpectedStore(tmp_path / "e.db"), at=NOW)
    assert len(split.active) == 1
    assert sorted(split.active[0].pids) == [1, 2] and split.active[0].since == NOW - 2 * HOUR


def test_a_marked_pair_folds_too(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db", spawn=lambda work: None)
    store.mark("u1", shell(pid=1), NOW)
    split = split_items("u1", [shell(pid=1), shell(pid=2)], store=store, at=NOW)
    assert split.active == () and len(split.expected) == 1 and split.expected[0].pids == (1, 2)


def test_two_long_commands_with_one_opening_get_different_keys_and_the_full_text_goes_nowhere(tmp_path: Path):
    opening = "cd /Users/u/some/very/long/project/folder/name/that/keeps/going && source venv/bin/activate && " * 2
    a, b = real_shell_item(opening + "node scripts/listen.js --wait"), real_shell_item(opening + "ssh host rsync -a /data /backup")
    assert a.detail == b.detail
    assert a.key != b.key
    assert real_shell_item(opening.replace(" && ", "  &&  ") + "node scripts/listen.js --wait").key == a.key
    assert real_shell_item("scp -p f h:/x").key != real_shell_item("scp -P f h:/x").key
    secret = "ghp_" + "a1B2" * 9
    one = real_shell_item("curl -H 'Bearer %s' https://h" % secret)
    two = real_shell_item("curl -H 'Bearer %s' https://h" % secret.replace("a1B2", "c3D4"))
    assert one.key != two.key and secret not in one.detail
    ExpectedStore(tmp_path / "e.db").mark("u1", a, NOW)
    raw = (tmp_path / "e.db").read_bytes()
    assert b"listen.js" not in raw and b"rsync" not in raw
    assert "listen.js" not in repr(a.to_wire())


def test_a_restarted_command_with_a_new_port_or_temp_path_is_a_new_item():
    assert real_shell_item("ssh -N -L 5001:h:80 h").key != real_shell_item("ssh -N -L 5002:h:80 h").key
    assert real_shell_item("node w.js --out /tmp/w.Xa81").key != real_shell_item("node w.js --out /tmp/w.Pq20").key


def test_twenty_marked_shells_cannot_hide_a_frozen_pane(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db", spawn=lambda work: None)
    olds = [shell("listener %d" % n, pid=n, kind=C.KIND_LEFTOVER_SHELL, since=NOW - 30 * HOUR) for n in range(25)]
    for old in olds:
        store.mark("u1", old, NOW)
    frozen_item = StuckItem(C.KIND_FROZEN_PANE, NOW, "busy, but the screen has not changed", (), "frozen", "", "screen:abc")
    split = split_items("u1", D.order_items(olds + [frozen_item]), store=store, at=NOW)
    assert [i.kind for i in split.active] == [C.KIND_FROZEN_PANE]
    assert len(split.expected) == C.MAX_ITEMS


def frozen(digest: str, since: datetime) -> StuckItem:
    inputs = StuckInputs(now=NOW, registry_busy=True, session_monitor=False, pane_unchanged_since=since, pane_digest=digest)
    return D.frozen_pane(inputs)[0]


def test_a_frozen_pane_keeps_its_key_across_a_restart_and_a_failed_capture_but_not_a_different_screen():
    before = frozen("h1", NOW - HOUR)
    assert frozen("h1", NOW - timedelta(minutes=11)).key == before.key
    assert frozen("h2", NOW - HOUR).key != before.key
    one, two, other = PaneWatch(), PaneWatch(), PaneWatch()
    for watch in (one, two):
        watch.record("s", "the same screen", NOW - timedelta(minutes=30), claude=False)
    other.record("s", "another screen", NOW, claude=False)
    assert one.unchanged_digest("s") == two.unchanged_digest("s") != other.unchanged_digest("s")
    assert "the same screen" not in (one.unchanged_digest("s") or "")


def test_codex_silent_is_keyed_on_its_rollout_and_that_file_s_last_write():
    def silent(rollout, written, screen=NOW - HOUR):
        inputs = StuckInputs(now=NOW, codex_busy=True, codex_output_at=written, pane_unchanged_since=screen, codex_rollout=rollout)
        return D.codex_silent(inputs)[0]
    base = silent("/r/a.jsonl", NOW - 2 * HOUR)
    assert silent("/r/a.jsonl", NOW - 2 * HOUR, screen=NOW - timedelta(minutes=20)).key == base.key
    assert silent("/r/a.jsonl", NOW - 3 * HOUR).key != base.key and silent("/r/b.jsonl", NOW - 2 * HOUR).key != base.key


def test_an_open_tool_call_is_keyed_on_its_name_and_time():
    def call(name, at):
        return D.open_tool_call(StuckInputs(now=NOW, registry_busy=True, session_monitor=False, open_tool=(name, at)))[0]
    assert call("crosstalk_wait", NOW - HOUR).key == call("crosstalk_wait", NOW - HOUR).key
    assert call("crosstalk_wait", NOW - HOUR).key != call("crosstalk_wait", NOW - 2 * HOUR).key


def test_sub_agents_are_keyed_on_their_own_id_not_on_a_generic_label():
    def parked(agent, label="nightly listener"):
        return D.parked_waits(StuckInputs(now=NOW, parked=(ParkedFact(agent, NOW - 3 * HOUR, label),)))[0]
    assert parked("a1").key != parked("a2").key
    assert parked("a1").key == parked("a1", "renamed").key
    stalled = D.stalled_agents(StuckInputs(now=NOW, stalled=(StalledFact("a1", "nightly listener", NOW),)))[0]
    assert stalled.key == parked("a1").key


def test_a_credential_in_a_sub_agent_label_reaches_neither_the_detail_nor_the_store(tmp_path: Path):
    token = "ghp_" + "a1B2" * 9
    p = D.parked_waits(StuckInputs(now=NOW, parked=(ParkedFact("a1", NOW - 3 * HOUR, "use " + token),)))[0]
    s = D.stalled_agents(StuckInputs(now=NOW, stalled=(StalledFact("a1", "use " + token, NOW),)))[0]
    for item in (p, s):
        assert token not in item.detail and token not in item.match_text
    ExpectedStore(tmp_path / "e.db").mark("u1", s, NOW)
    assert token.encode() not in (tmp_path / "e.db").read_bytes()


def test_the_last_matched_refresh_is_queued_not_written_on_the_callers_thread(tmp_path: Path):
    queued = []
    store = ExpectedStore(tmp_path / "e.db", spawn=queued.append)
    item = shell()
    store.mark("u1", item, NOW - timedelta(days=2))
    store.touch("u1", [item.key], NOW)
    assert len(queued) == 1
    stored = sqlite3.connect(tmp_path / "e.db").execute("SELECT last_matched_at FROM stuck_expected").fetchone()[0]
    assert stored.startswith((NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"))
    store.touch("u1", [item.key], NOW)
    assert len(queued) == 1
    queued[0]()
    stored = sqlite3.connect(tmp_path / "e.db").execute("SELECT last_matched_at FROM stuck_expected").fetchone()[0]
    assert stored.startswith(NOW.strftime("%Y-%m-%dT%H:%M"))


def test_a_listing_pass_does_not_wait_behind_a_locked_file(tmp_path: Path):
    store = ExpectedStore(tmp_path / "e.db", spawn=lambda work: threading.Thread(target=work, daemon=True).start())
    item = shell()
    store.mark("u1", item, NOW - timedelta(days=2))
    store.marks_for("u1")
    lock = sqlite3.connect(tmp_path / "e.db", isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        started = time.monotonic()
        for _ in range(5):
            split_items("u1", [item], store=store, at=NOW)
        assert time.monotonic() - started < 0.3
    finally:
        lock.execute("ROLLBACK")
        lock.close()


def test_a_failed_last_matched_write_backs_off_and_logs_once(tmp_path: Path, monkeypatch):
    clock = [0.0]
    store = ExpectedStore(tmp_path / "e.db", clock=lambda: clock[0], spawn=lambda work: work())
    item = shell()
    store.mark("u1", item, NOW - timedelta(days=2))
    attempts = []

    def broken(path, apply):
        attempts.append(1)
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(ExpectedStore, "_run", staticmethod(broken))
    with structlog.testing.capture_logs() as logs:
        for _ in range(6):
            clock[0] += 3
            store.touch("u1", [item.key], NOW)
    assert len(attempts) == 1
    assert [e["event"] for e in logs] == ["stuck_expected_touch_failed"]
    clock[0] += C.EXPECTED_RETRY_SECONDS
    store.touch("u1", [item.key], NOW)
    assert len(attempts) == 2


class _Manager:
    def __init__(self, items):
        self._attention_watcher = SimpleNamespace(observation_for=lambda sid, now=None: SimpleNamespace(
            evidence=SimpleNamespace(stuck=items), stale=False, observed_at=NOW))

    async def get_session_info(self, session_id):
        return SimpleNamespace(agent_family=None, session=SimpleNamespace(id=session_id), session_uuid="uuid-1")


@pytest.fixture
def http(monkeypatch, tmp_path):
    import src.api.parked_work_listing as listing
    monkeypatch.setattr(stuck_routes, "refuse_remote", lambda *a, **k: None)
    monkeypatch.setattr(listing, "fresh_claude_observation", lambda w, i, n: w.observation_for("x"))
    monkeypatch.setattr(expected, "_STORE", ExpectedStore(tmp_path / "expected.db", spawn=lambda work: None))
    monkeypatch.setattr(expected, "known_session_uuids", lambda: None)
    app = FastAPI()
    app.include_router(stuck_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: None
    app.dependency_overrides[require_peer_sessions] = lambda: None
    app.state.session_manager = _Manager((shell("make build"), shell("make build", pid=8)))
    return TestClient(app)


def test_the_mark_and_undo_routes_write_off_the_event_loop(http, monkeypatch):
    on_loop = []
    for name in ("mark", "unmark"):
        real = getattr(ExpectedStore, name)

        def spy(self, *args, _real=real, **kwargs):
            on_loop.append(asyncio._get_running_loop() is not None)
            return _real(self, *args, **kwargs)
        monkeypatch.setattr(ExpectedStore, name, spy)
    body = http.get("/api/v1/sessions/ses_1/stuck").json()
    assert len(body["items"]) == 1 and sorted(body["items"][0]["pids"]) == [7, 8]
    item_id = body["items"][0]["id"]
    assert http.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": item_id}).status_code == 200
    assert http.delete("/api/v1/sessions/ses_1/stuck/expected/" + item_id).status_code == 200
    assert on_loop == [False, False]


def test_a_marked_command_that_is_not_running_now_is_listed_and_can_be_undone(http):
    item_id = http.get("/api/v1/sessions/ses_1/stuck").json()["items"][0]["id"]
    http.post("/api/v1/sessions/ses_1/stuck/expected", json={"item_id": item_id})
    http.app.state.session_manager = _Manager(())
    body = http.get("/api/v1/sessions/ses_1/stuck").json()
    assert body["items"] == [] and [i["id"] for i in body["expected"]] == [item_id] and body["expected"][0]["pids"] == []
    after = http.delete("/api/v1/sessions/ses_1/stuck/expected/" + item_id).json()
    assert after["expected"] == []


@pytest.mark.parametrize("content", [b"", b"x" * 5000], ids=["zero-byte", "garbage"])
def test_a_damaged_or_empty_store_is_set_aside_and_the_next_mark_works(tmp_path: Path, content: bytes):
    path = tmp_path / "e.db"
    path.write_bytes(content)
    store = ExpectedStore(path)
    item = shell()
    with structlog.testing.capture_logs() as logs:
        assert store.marks_for("u1") == {}
        store.mark("u1", item, NOW)
    assert set(store.marks_for("u1") or {}) == {item.key}
    assert set(ExpectedStore(path).marks_for("u1") or {}) == {item.key}
    if content:
        kept = [p for p in tmp_path.iterdir() if C.EXPECTED_DAMAGED_SUFFIX in p.name]
        assert len(kept) == 1 and kept[0].read_bytes() == content
        assert [e["event"] for e in logs].count("stuck_expected_damaged_set_aside") == 1


def test_a_locked_file_is_never_set_aside(tmp_path: Path):
    path = tmp_path / "e.db"
    ExpectedStore(path).mark("u1", shell(), NOW)
    other = ExpectedStore(path)
    lock = sqlite3.connect(path, isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(ExpectedStoreError):
            other.mark("u1", shell("other"), NOW)
    finally:
        lock.execute("ROLLBACK")
        lock.close()
    assert not [p for p in tmp_path.iterdir() if C.EXPECTED_DAMAGED_SUFFIX in p.name]
    assert len(ExpectedStore(path).marks_for("u1") or {}) == 1
