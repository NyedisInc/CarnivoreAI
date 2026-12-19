
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, FrozenSet, Iterable, Optional

import pytest
from fastapi import HTTPException

from src.plugins.host import session_origins as host_origins
from src.plugins.save.offload import batch as batch_mod
from src.plugins.save.offload import batch_routes, daily, list_routes, report, routes, upkeep
from src.plugins.save.offload import constants as C
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk import session_origins as origins
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import ChainSnapshot, SessionFacts
from tests.python.cplugs.save.offload.fleet import build_fleet, conv_id, ledger_of, store_settings

DAY = 86400.0


def asleep_fleet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, agent: Iterable[str], idle_days: float = 6.0, sessions: int = 3, **switches: Any) -> Any:
    world = build_fleet(tmp_path, monkeypatch, sessions)
    idle = time.time() - idle_days * DAY
    rows = tuple(SessionFacts(f"S{i}", None, 1, "local", "stopped", "slept_by_user", False, True, conv_id(i), idle) for i in range(1, sessions + 1))
    snapshot = ChainSnapshot(rows, {})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot)
    monkeypatch.setattr(routes.session_wakes, "scheduled", lambda asleep: frozenset())
    marked = frozenset(agent)
    monkeypatch.setattr(origins, "unnamed_agent_made", lambda: marked)
    world.live = store_settings(monkeypatch, **({"offloadEnabled": True, "offloadAgentDaily": True} | switches))
    monkeypatch.setattr(batch_routes, "RUNNER", batch_mod.BatchRunner())
    monkeypatch.setattr(batch_routes, "make_pace", lambda: Throttle(sleep=lambda _s: None))
    return world


def run_daily() -> Optional[Any]:
    out = batch_routes.start_agent_daily()
    assert batch_routes.RUNNER.join(timeout=60)
    return out


def offloaded(world: Any) -> FrozenSet[str]:
    return frozenset(ledger_of(world).read())


def test_an_agent_made_session_asleep_six_days_is_offloaded(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    out = run_daily()
    assert out is not None and out.idle_days == C.AGENT_ASLEEP_IDLE_DAYS
    assert offloaded(world) == {conv_id(1)} and not world.transcript(conv_id(1)).exists()


def test_a_session_joe_made_asleep_six_days_is_not_offloaded(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    run_daily()
    assert conv_id(2) not in offloaded(world) and world.transcript(conv_id(2)).exists()
    assert offloaded(world) == {conv_id(1)}


def test_nothing_qualifying_starts_no_batch(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=[])
    assert batch_routes.start_agent_daily() is None
    assert batch_routes.RUNNER.latest() is None and offloaded(world) == frozenset()


def test_an_agent_made_session_asleep_under_five_days_stays(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"], idle_days=3.0)
    assert batch_routes.start_agent_daily() is None
    assert world.transcript(conv_id(1)).exists()


def test_a_closed_agent_made_session_is_not_taken(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    idle = time.time() - 6 * DAY
    closed = ChainSnapshot((SessionFacts("S1", None, 1, "local", "stopped", "closed_by_user", False, False, conv_id(1), idle),), {})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: closed)
    assert batch_routes.start_agent_daily() is None and world.transcript(conv_id(1)).exists()


def test_the_agent_bar_is_not_a_general_bar(tmp_path, monkeypatch) -> None:
    asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    evaluator, _ready = routes.open_install()
    verdict = evaluator.session("S1")
    assert verdict is not None and not verdict.offloadable and C.REASON_ASLEEP in verdict.reasons


def test_the_daily_switch_off_does_nothing(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"], offloadAgentDaily=False)
    with pytest.raises(HTTPException) as caught:
        batch_routes.start_agent_daily()
    assert caught.value.status_code == 409 and caught.value.detail["code"] == C.CODE_AGENT_DAILY_DISABLED
    assert daily.tick(world.vault.root, world.state, time.time()) is False
    assert world.transcript(conv_id(1)).exists() and batch_routes.RUNNER.latest() is None


def test_the_offload_switch_off_does_nothing_even_with_the_daily_switch_on(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"], offloadEnabled=False)
    with pytest.raises(HTTPException) as caught:
        batch_routes.start_agent_daily()
    assert caught.value.detail["code"] == C.CODE_OFFLOAD_DISABLED
    assert daily.tick(world.vault.root, world.state, time.time()) is False and world.transcript(conv_id(1)).exists()


def test_readiness_false_offloads_nothing(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    monkeypatch.setattr(report, "readiness", lambda *a, **k: report.Readiness(False, (C.BLOCKER_ICLOUD_PATH,)))
    with pytest.raises(HTTPException) as caught:
        batch_routes.start_agent_daily()
    assert caught.value.detail["code"] == C.CODE_NOT_READY
    assert world.transcript(conv_id(1)).exists() and offloaded(world) == frozenset()


def test_a_wake_scheduled_agent_session_is_kept(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    monkeypatch.setattr(routes.session_wakes, "scheduled", lambda asleep: frozenset({"S1"}))
    assert batch_routes.start_agent_daily() is None and world.transcript(conv_id(1)).exists()


def test_unreadable_creator_records_offload_nothing(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    monkeypatch.setattr(origins, "unnamed_agent_made", lambda: (_ for _ in ()).throw(origins.SessionOriginsUnreadable("OperationalError")))
    with pytest.raises(HTTPException) as caught:
        batch_routes.start_agent_daily()
    assert caught.value.status_code == 503 and world.transcript(conv_id(1)).exists()


def test_the_tick_runs_once_a_day_and_records_the_outcome(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    now = time.time()
    assert daily.tick(world.vault.root, world.state, now) is True
    daily._JOB.join(timeout=60)
    assert offloaded(world) == {conv_id(1)}
    memory = daily._read(world.vault.root)
    assert memory["last_result"]["offloaded"] == 1 and memory["last_result"]["state"] == C.BATCH_DONE
    assert daily.tick(world.vault.root, world.state, now + 3600) is False
    assert daily.due(world.vault.root, now + C.AGENT_DAILY_SECONDS + 1) is True


def test_a_run_that_could_not_start_tries_again_in_an_hour_not_a_day(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    monkeypatch.setattr(report, "readiness", lambda *a, **k: report.Readiness(False, (C.BLOCKER_ICLOUD_PATH,)))
    now = time.time()
    assert daily.tick(world.vault.root, world.state, now) is True
    daily._JOB.join(timeout=60)
    assert daily._read(world.vault.root)["last_result"]["code"] == C.CODE_NOT_READY
    assert daily.due(world.vault.root, now + 60) is False and daily.due(world.vault.root, now + C.AGENT_DAILY_RETRY_SECONDS + 1) is True


def test_the_followers_maintenance_step_ticks_the_daily_run(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    upkeep.run(world.vault, world.state, time.time())
    daily._JOB.join(timeout=60)
    assert offloaded(world) == {conv_id(1)}


def make_db(rows: Iterable[tuple]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE sessions (session_uuid TEXT, title TEXT)")
    conn.execute("CREATE TABLE session_creators (session_uuid TEXT PRIMARY KEY, creator_uuid TEXT NOT NULL, created_at TEXT NOT NULL, created_title TEXT)")
    conn.execute("CREATE TABLE agent_spawn_links (child_uuid TEXT, parent_uuid TEXT, parent_kind TEXT, created_title TEXT)")
    for uuid, title, creator, created, spawn in rows:
        conn.execute("INSERT INTO sessions VALUES (?, ?)", (uuid, title))
        if creator:
            conn.execute("INSERT INTO session_creators VALUES (?, ?, 'x', ?)", (uuid, creator, created))
        if spawn:
            conn.execute("INSERT INTO agent_spawn_links VALUES (?, 'p2', ?, ?)", (uuid, spawn, created))
    return conn


def test_the_reader_counts_untitled_and_still_agent_named_sessions_only() -> None:
    conn = make_db([("untitled", None, "p1", None, None), ("blank", "  ", "p1", "x", None), ("agent-named", "scout", "p1", "scout", None),
                    ("spawn-named", "worker", None, "worker", "session"), ("renamed", "Joe's name", "p1", "scout", None),
                    ("joe-made", None, None, None, None), ("old-row-titled", "something", "p1", None, None)])
    assert host_origins.unnamed_from(conn) == {"untitled", "blank", "agent-named", "spawn-named"}


def test_a_spawn_by_an_external_caller_is_the_owners() -> None:
    conn = make_db([("by-phone", None, None, None, "external"), ("by-pane", None, None, None, "session")])
    assert host_origins.unnamed_from(conn) == {"by-pane"}


def test_the_reader_raises_when_the_creator_table_is_missing() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE sessions (session_uuid TEXT, title TEXT)")
    with pytest.raises(origins.SessionOriginsUnreadable):
        host_origins.unnamed_from(conn)


def test_the_v114_step_adds_the_column_to_a_pre_migration_database_and_keeps_its_rows() -> None:
    from src.core import db_models, db_steps
    from src.core.mcp.session_creators_ddl import apply_v114

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE session_creators (session_uuid TEXT PRIMARY KEY, creator_uuid TEXT NOT NULL, created_at TEXT NOT NULL)")
    conn.execute("CREATE TABLE agent_spawn_links (child_id TEXT PRIMARY KEY, child_uuid TEXT, parent_kind TEXT)")
    conn.execute("INSERT INTO session_creators VALUES ('u1', 'p1', 'x')")
    apply_v114(conn)
    apply_v114(conn)
    assert conn.execute("SELECT created_title FROM session_creators").fetchall() == [(None,)]
    assert "created_title" in [r[1] for r in conn.execute("PRAGMA table_info(agent_spawn_links)")]
    assert db_models.CURRENT_SCHEMA_VERSION >= 114 and 113 in db_steps.STEPS


def test_a_new_creator_row_copies_the_title_given_at_create(tmp_path, monkeypatch) -> None:
    from src.core.flow_data import spawn_links
    from src.core.mcp import session_creators

    path = tmp_path / "t.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sessions (session_uuid TEXT, title TEXT)")
    db.execute("CREATE TABLE session_creators (session_uuid TEXT PRIMARY KEY, creator_uuid TEXT NOT NULL, created_at TEXT NOT NULL, created_title TEXT)")
    db.execute("CREATE TABLE agent_spawn_links (child_id TEXT PRIMARY KEY, child_uuid TEXT, parent_id TEXT NOT NULL, parent_uuid TEXT, parent_kind TEXT NOT NULL,"
               " task_message_id TEXT, peer_install_id TEXT, spawned_at REAL NOT NULL, created_title TEXT)")
    db.executemany("INSERT INTO sessions VALUES (?, ?)", [("named", "scout"), ("bare", None)])
    db.commit()
    db.close()
    monkeypatch.setattr(session_creators, "_connect", lambda: sqlite3.connect(path))
    monkeypatch.setattr(spawn_links.main_db, "open_main", lambda: sqlite3.connect(path))
    session_creators._store("named", "p1")
    session_creators._store("bare", "p1")
    spawn_links.record_spawn(child_id="ses_n", child_uuid="named", parent_id="ses_p", parent_uuid="p1", parent_kind="session", task_message_id=None)
    check = sqlite3.connect(path)
    assert dict(check.execute("SELECT session_uuid, created_title FROM session_creators")) == {"named": "scout", "bare": None}
    assert check.execute("SELECT created_title FROM agent_spawn_links").fetchall() == [("scout",)]


def test_turning_the_daily_switch_off_mid_run_stops_the_next_session(tmp_path, monkeypatch) -> None:
    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    world.live["offloadAgentDaily"] = False
    result = batch_routes.offload_one("S1", agent_bar=True)
    assert not result.ok and result.code == C.CODE_AGENT_DAILY_DISABLED and world.transcript(conv_id(1)).exists()
    assert batch_routes.offload_one("S1").code != C.CODE_AGENT_DAILY_DISABLED


def test_the_run_thread_waits_a_bounded_time_and_warns(tmp_path, monkeypatch) -> None:
    from structlog.testing import capture_logs

    world = asleep_fleet(tmp_path, monkeypatch, agent=["S1"])
    seen = []
    real = batch_routes.RUNNER.join
    monkeypatch.setattr(batch_routes.RUNNER, "join", lambda timeout=None: (seen.append(timeout), real(60), False)[2])
    with capture_logs() as logs:
        daily._job(world.vault.root, time.time())
    assert seen == [C.AGENT_DAILY_JOIN_SECONDS]
    assert any(e["event"] == "offload_daily_still_running" and e["kind"] == "agent" and e["log_level"] == "warning" for e in logs)


def test_the_list_answer_carries_the_daily_switch(tmp_path, monkeypatch) -> None:
    asleep_fleet(tmp_path, monkeypatch, agent=[], offloadAgentDaily=True)
    assert list_routes.list_page(None, None, 10).agent_daily is True
    store_settings(monkeypatch, offloadEnabled=True)
    assert list_routes.list_page(None, None, 10).agent_daily is False
