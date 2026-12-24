
from __future__ import annotations

import asyncio
import sqlite3
import uuid
from contextlib import closing
from types import SimpleNamespace

import pytest

from src.config import settings
from src.core import session_sleep, session_store
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.sessions import session_rows
from tests.python.cplugs.taskmanager.test_task_manager_routes import app, client  # noqa: F401

_WHEN = "2026-12-01T10:00:00Z"
_BOARD = "/api/v1/cplugs/huddle"


def _insert(conn, **columns) -> None:
    number = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] + 1
    row = {"session_uuid": f"u{number}", "project_id": 1, "working_dir": "/tmp/proj", "tmux_socket": "cloude",
           "tmux_name": f"carnivore_{number}", "tmux_created_epoch": 1790000000 + number, "origin": "created",
           "agent_type": "cld", "agent_family": "claude", "claude_session_uuid": str(uuid.UUID(int=number)),
           "lifecycle": "stopped", "lifecycle_source": "slept_by_user", "lifecycle_checked_at": _WHEN,
           "last_seen_running_at": _WHEN, "created_at": _WHEN, "updated_at": _WHEN, "title": f"agent {number}"}
    row.update(columns)
    conn.execute(f"INSERT INTO sessions ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))


@pytest.fixture()
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "state_dir_override", str(tmp_path))
    ensure_db_migrated(tmp_path, 4, "0.8.2")
    from src.core import session_transcript_presence
    from src.core.attention import codex_pane_home
    from src.core.session_token_usage import claude_reader
    monkeypatch.setattr(codex_pane_home, "pane_codex_home", lambda *_a, **_k: None)
    monkeypatch.setattr(claude_reader, "locate_transcript", lambda *_a, **_k: SimpleNamespace(outcome="found"))
    monkeypatch.setattr(session_transcript_presence, "codex_rollout_presence", lambda *_a, **_k: SimpleNamespace(missing=False))
    with closing(connect(db_path_for(tmp_path))) as conn:
        conn.execute("INSERT INTO projects (id, display_name, root, raw_path, source, created_at, updated_at) "
                     "VALUES (1, 'proj', '/tmp/proj', '/tmp/proj', 'config', ?, ?)", (_WHEN, _WHEN))
        _insert(conn, lifecycle="running", lifecycle_source="reconcile")
        _insert(conn, title=None, claude_title="from claude", short_description="short", long_description="long")
        _insert(conn, lifecycle_source="slept_by_timer", agent_family="codex", agent_type="codex")
        _insert(conn, lifecycle_source="pane_dead")
        _insert(conn, lifecycle_source="pane_dead", agent_family="codex", agent_type="codex", launch_record="{}")
        _insert(conn, lifecycle_source="pane_dead", agent_family="custom", agent_type="agy-main")
        _insert(conn, lifecycle_source="tmux_missing", last_work_at=_WHEN, model="opus")
        _insert(conn, lifecycle_source=None)
        _insert(conn, lifecycle_source="closed_by_user", agent_family="custom", claude_session_uuid=None)
        _insert(conn, lifecycle_source="import", tmux_created_epoch=None, tmux_name=None, origin="imported")
        _insert(conn, archived_at=_WHEN)
        _insert(conn, host_key="peer-abc")
        _insert(conn, kind="automated")
        _insert(conn, parent_session_id=1, tmux_created_epoch=None, fork_kind="clear")
        conn.commit()
    return tmp_path


def _stored(state):
    from src.api import asleep_brief, blueprints_reuse, session_listing_collections, session_recent_routes
    from src.api import projects_history_routes, session_records_routes, session_sleep_routes
    from src.core.automations import session_tree
    from src.core.descriptions import roster
    from src.core.federation import peer_serve
    from src.core.project_history import HistoryQuery, build_history
    from src.core.project_history.query import RowFacts
    from src.core.sessions import recent_rows, same_title
    from src.core.sessions_data import service

    db = db_path_for(state)
    app = SimpleNamespace(session_manager=None)
    facts = RowFacts(family_of=session_records_routes._session_record_payload.__globals__["_family_name_for_row"],
                     live_id_of=lambda _row: None, transcripts=set(), theme_of=lambda _project: None, offloaded=set())
    out = {
        "brief": [asleep_brief.brief_of(r) for r in asleep_brief.read_asleep_rows(db)],
        "reuse": blueprints_reuse._asleep_rows(),
        "peer": peer_serve.serve_asleep_to_peer(lambda: connect(db, create=False)),
        "names": session_sleep.reserved_names(set(), db_path=db),
        "asleep": asyncio.run(session_sleep_routes._assemble_asleep_rows(app, [])),
        "records": asyncio.run(session_records_routes.stored_record_rows(app, include_automated=True)),
        "archived": asyncio.run(session_records_routes.stored_record_rows(app, keep=session_records_routes.is_archived_row)),
        "joined": asyncio.run(session_records_routes.stored_record_rows(
            app, keep=lambda row: session_listing_collections.running_join_row(row, set()))),
        "raw": {k: (r.get("origin"), r.get("kind"), r.get("archived_at")) for k, r in service._raw_rows().items()},
        "recent": session_recent_routes._records(recent_rows.cached_rows(db, True, True)),
        "same_title": same_title.stopped_same_title(db, "/tmp/proj", "agent 7"),
        "tree": session_tree.read_inputs(),
    }
    with closing(connect(db, create=False)) as conn:
        out["roster"] = roster.build_roster(roster.read_context(conn), [], scope="all", detail=True)
    for lineage in (False, True):
        projects, rows = projects_history_routes._read_rows(state, include_automated=True, include_conversations=lineage)
        query = HistoryQuery.parse(q=None, state=None, agent=None, since=None, until=None, project_state=None,
                                   include_empty=True, project=None, sort=None, offset=0, limit=50, session_limit=50,
                                   offloaded=False)
        out[f"history{lineage}"] = build_history(projects, rows, query, facts)
        query = HistoryQuery.parse(q="claude", state=None, agent=None, since=None, until=None, project_state=None,
                                   include_empty=True, project=None, sort=None, offset=0, limit=50, session_limit=50,
                                   offloaded=False)
        out[f"search{lineage}"] = build_history(projects, rows, query, facts)
        out[f"held{lineage}"] = [(r.get("claude_session_uuid"), r.get("host_key"), r.get("tmux_name")) for r in rows]
    return out


def test_every_narrowed_listing_answers_as_the_full_read_did(state, monkeypatch):
    from src.core.db_reuse.change_cache import HOT_READS

    monkeypatch.setattr(HOT_READS, "fetch", lambda _db, _key, load: load())
    narrow = _stored(state)
    real = session_store.select_sessions
    monkeypatch.setattr(session_store, "select_sessions",
                        lambda conn, _columns, *a, **k: real(conn, None, *a, **k))
    full = _stored(state)
    for name, answer in full.items():
        assert narrow[name] == answer, name
    assert len(narrow["asleep"]) == 6 and len(narrow["records"]) == 13


def test_the_asleep_and_closed_sql_filters_drop_no_row_the_predicates_keep(state):
    with closing(connect(db_path_for(state), create=False)) as conn:
        every = session_store.list_sessions(conn, lifecycle="stopped", include_archived=False, include_automated=False)
        asleep = [r["id"] for r in session_sleep.asleep_rows(conn)]
        closed = [r["id"] for r in session_sleep.closed_rows(conn)]
        narrowed = session_sleep.asleep_rows(conn, ("title",))
    assert asleep == [r["id"] for r in every if session_sleep.is_asleep(r)]
    assert closed == [r["id"] for r in every if session_sleep.is_closed(r)
                      and (r["claude_session_uuid"] or r["agent_family"] == "custom")]
    assert 8 in closed
    with pytest.raises(session_rows.UnreadColumnError):
        narrowed[0].get("model")


def test_a_column_that_was_not_read_raises_and_never_reads_as_empty(state):
    with closing(connect(db_path_for(state), create=False)) as conn:
        row = session_store.list_sessions(conn, columns=("id",))[0]
    for read in (lambda r: r["title"], lambda r: r.get("title"), lambda r: "title" in r):
        with pytest.raises(session_rows.UnreadColumnError):
            read(row.copy())
    assert row.get("host_label") is None and "host_label" not in row
    row["host_label"] = "studio"
    assert row.copy()["host_label"] == "studio"


def test_every_column_list_names_real_columns(state):
    from src.api import projects_history_routes
    from src.core.descriptions import roster
    from src.core.federation import peer_serve

    with closing(connect(db_path_for(state), create=False)) as conn:
        real = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
    for listed in (session_rows.ROW_STATE_COLUMNS, session_rows.RECORD_COLUMNS, projects_history_routes._HISTORY_COLUMNS,
                   roster._COLUMNS, peer_serve._PEER_ASLEEP_COLUMNS):
        assert set(listed) <= real, set(listed) - real


@pytest.fixture()
def board(client, app):  # noqa: F811
    from src.plugins.taskmanager import service

    ids = {}
    for name in ("done_first", "open", "swarm_open", "review", "done", "swarm_done", "asking", "unsent", "tail"):
        ids[name] = client.post(f"{_BOARD}/lists/12/items", json={"text": name}).json()["id"]
        client.post(f"{_BOARD}/items/{ids[name]}/messages", json={"text": f"reply on {name}"})
    for name in ("done_first", "done", "swarm_done", "asking", "unsent"):
        client.patch(f"{_BOARD}/items/{ids[name]}", json={"approved": True})
    client.patch(f"{_BOARD}/items/{ids['review']}", json={"state": "review"})
    group = client.post(f"{_BOARD}/lists/12/groups", json={"name": "widgets"}).json()
    store = service.store(app.state.cplugs_host.context("taskmanager"))
    with closing(store._connect(True)) as conn, conn:
        conn.execute("UPDATE work_items SET claude_read_seq = joe_seq WHERE id != ?", (ids["unsent"],))
        conn.execute("UPDATE work_items SET lane = 'swarm' WHERE id IN (?, ?)", (ids["swarm_open"], ids["swarm_done"]))
        conn.execute("UPDATE work_items SET group_id = ? WHERE id IN (?, ?, ?)",
                     (group.get("id") or group["group"]["id"], ids["review"], ids["done"], ids["tail"]))
        conn.execute("UPDATE work_messages SET kind = 'question', answered = 0, closed_open = 1 WHERE item_id = ?", (ids["asking"],))
    return store, ids


def test_the_board_answers_as_the_full_card_read_did(board, monkeypatch):
    from src.plugins.taskmanager import lifecycle, store_reads
    from src.plugins.taskmanager.wire import ITEM_COLS

    store, _ids = board

    def read() -> list:
        answers = []
        for view in (lifecycle.VIEW_AREA, lifecycle.VIEW_STATUS):
            store._view = view
            answers += [store.list_items("12", hide_swarm=h, live_only=v) for h in (False, True) for v in (False, True)]
            answers += [store.done_page("12", hide_swarm=h, limit=2, offset=o) for h in (False, True) for o in (0, 2)]
        return answers

    narrow = read()
    monkeypatch.setattr(store_reads, "SKIM_COLS", ITEM_COLS)
    assert read() == narrow


def test_the_board_loads_no_thread_or_card_it_will_not_send(board, monkeypatch):
    from src.plugins.taskmanager import store_reads

    store, ids = board
    threads, cards = [], []
    real_threads, real_cards = store_reads.StoreReads._threads, store_reads._cards
    monkeypatch.setattr(store_reads.StoreReads, "_threads",
                        staticmethod(lambda conn, wanted: threads.extend(wanted) or real_threads(conn, wanted)))
    monkeypatch.setattr(store_reads, "_cards", lambda conn, wanted: cards.extend(wanted) or real_cards(conn, wanted))
    shown = store.list_items("12", hide_swarm=True, live_only=True)["items"]
    assert sorted(threads) == sorted(i["id"] for i in shown) and ids["swarm_open"] not in threads
    assert set(cards) == set(threads) | {ids["swarm_open"]}
    every = {i["id"]: i["number"] for i in store.list_items("12")["items"]}
    assert all(i["number"] == every[i["id"]] for i in shown)


def test_the_aggregate_builds_no_summary_when_a_list_has_a_cursor(board, monkeypatch):
    store, _ids = board
    monkeypatch.setattr(store, "summary", lambda **_k: pytest.fail("summary built"))
    assert store._build_aggregate(False)["groups"]


def test_the_newest_status_line_lookup_uses_the_thread_index(board):
    store, _ids = board
    with closing(store._connect(False)) as conn:
        plan = " ".join(r[3] for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT MAX(seq) FROM work_messages WHERE item_id = 1 AND author_key = 'status'"))
    assert "work_messages_item_author" in plan, plan


def test_one_callers_job_sums_read_from_the_two_filtered_indexes(tmp_path):
    from src.core.pack.jobs import store as job_store

    with closing(job_store._open(tmp_path / "pack-jobs.db")) as conn:
        plans = [" ".join(r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN SELECT {what} FROM jobs WHERE {where}", ("a",)))
                 for what, where in (("peer_label", "peer_install_id IS NOT NULL AND caller_session IN (?)"),
                                     ("usage_json", "body = 'agent' AND usage_json IS NOT NULL AND caller_session IN (?)"))]
    assert "jobs_caller_peer" in plans[0] and "jobs_caller_usage" in plans[1], plans


def test_the_tracked_file_list_is_kept_but_never_misses_a_new_file(tmp_path):
    from src.core.stats import external_agent_names as names

    path, reads = tmp_path / "stats.db", []
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE plugin_cursors (path TEXT PRIMARY KEY, conversation_id TEXT, family TEXT)")
        conn.execute("INSERT INTO plugin_cursors VALUES ('/a', 'one', 'claude'), ('/b', 'two', 'codex')")

    def connect(**_kwargs):
        conn = sqlite3.connect(path)
        conn.set_trace_callback(reads.append)
        return conn

    def write(sql: str) -> None:
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(sql)

    names.forget()
    stub = SimpleNamespace(state_dir=tmp_path, connect=connect)
    full = lambda: sum(1 for sql in reads if sql.endswith("rowid > 0"))  # noqa: E731
    assert [r[0] for r in names._cursor_rows(stub, now=0)] == ["one", "two"]
    assert [r[0] for r in names._cursor_rows(stub, now=10)] == ["one", "two"] and full() == 1
    write("INSERT INTO plugin_cursors VALUES ('/c', 'three', 'claude')")
    assert [r[0] for r in names._cursor_rows(stub, now=20)] == ["one", "two", "three"] and full() == 1
    write("DELETE FROM plugin_cursors WHERE path = '/a'")
    assert len(names._cursor_rows(stub, now=30)) == 3
    assert [r[0] for r in names._cursor_rows(stub, now=301)] == ["two", "three"]
    write("DELETE FROM plugin_cursors")
    write("INSERT INTO plugin_cursors VALUES ('/d', 'rebuilt', 'claude')")
    assert [r[0] for r in names._cursor_rows(stub, now=302)] == ["rebuilt"]
    names.forget()


def test_a_caught_up_backlog_is_kept_longer_than_a_backlog(tmp_path, monkeypatch):
    from src.core.pipeline import lag

    found, walks = [lag.Lag(1, 0, 0)], []
    monkeypatch.setattr(lag, "compute", lambda *_a: walks.append(1) or found[0])
    lag.forget()
    plugin = SimpleNamespace(id="stats")
    ask = lambda at: lag.lag_of(tmp_path, tmp_path / "app.db", plugin, now=at)  # noqa: E731
    for at in (0, 31, 179):
        ask(at)
    assert len(walks) == 1
    found[0] = lag.Lag(1, 10, 1)
    ask(181), ask(200), ask(212)
    assert len(walks) == 3
    lag.forget()
