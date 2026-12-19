from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from src.core.db import db_path_for
from src.core.stats import agent_names, config, dimensions, project_groups, queries
from src.core.stats.plugin.extract import project_key
from src.core.stats.project_groups import OTHER_GROUP
from src.core.stats.store import StatsStore
from src.models.stats import QueryRequest
from tests.stats import seed

STAMP = int(datetime.fromisoformat("2026-03-08T06:00:00+00:00").timestamp())
ALPHA, BETA = "/work/alpha", "/work/beta"
SCRATCH = "/elsewhere/worktree-1"
GONE = "/deleted/folder"
USAGE = "INSERT INTO minute_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


@pytest.fixture
def store(tmp_path):
    value = StatsStore(tmp_path)
    value.initialize()
    config.ensure_schema(value)
    with sqlite3.connect(db_path_for(tmp_path)) as db:
        db.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT, raw_path TEXT, display_name TEXT, archived_at TEXT)")
        db.executemany("INSERT INTO projects (id,root,raw_path,display_name,archived_at) VALUES (?,?,?,?,NULL)",
                       [(1, ALPHA, ALPHA, "Alpha"), (2, BETA, BETA, "Beta")])
        db.execute("CREATE TABLE sessions (session_uuid TEXT, claude_session_uuid TEXT, project_id INTEGER, working_dir TEXT)")
        db.execute("CREATE TABLE lineage_edges (parent_type TEXT, parent_id TEXT, child_type TEXT, child_id TEXT, "
                   "edge_kind TEXT, link_basis TEXT, created_at TEXT)")
    project_groups.forget()
    return value


def _session(store, conversation: str, project_id: int | None, *, working_dir: str | None = None) -> None:
    with sqlite3.connect(db_path_for(store.state_dir)) as db:
        db.execute("INSERT INTO sessions VALUES (?,?,?,?)", (f"app-{conversation}", conversation, project_id, working_dir))


def _use(store, conversation: str, folder: str, tokens: int) -> None:
    with store.connect() as db:
        seed.execute(db, USAGE, (STAMP, "local", "claude", conversation, project_key(folder), "opus", "session",
                                 tokens, 0, 0, 0, 100, "v1", 1, 1, 0, "ok"))


def _query(**kwargs) -> QueryRequest:
    return QueryRequest.model_validate({"metric": "total_tokens", "from": "2026-03-08T06:00:00Z",
                                        "to": "2026-03-08T08:00:00Z", "scope": "local", **kwargs})


def _ranking(store) -> dict:
    ranked = queries.execute(store, _query(group_by="project", operation="ranking"))["ranking"]
    return {item["label"]: item["value"] for item in ranked}


def test_a_worktree_outside_the_project_counts_under_its_sessions_project(store):
    _session(store, "conv-wt", 1)
    _use(store, "conv-wt", SCRATCH, 40)
    _use(store, "conv-in", ALPHA, 10)
    assert _ranking(store) == {"Alpha": 50}


def test_a_deleted_folder_never_seen_anywhere_still_counts_under_the_session_project(store):
    _session(store, "conv-old", 2)
    _use(store, "conv-old", GONE, 25)
    assert _ranking(store) == {"Beta": 25}


def test_a_subagent_counts_through_its_parent_and_a_grandparent(store):
    _session(store, "root", 1)
    _use(store, "root:agent-a", SCRATCH, 5)
    _use(store, "codex-child", SCRATCH, 7)
    _use(store, "codex-grandchild", GONE, 11)
    with store.connect() as db:
        db.execute("UPDATE dim_source SET parent_conversation_id='root' WHERE conversation_id='codex-child'")
        db.execute("UPDATE dim_source SET parent_conversation_id='codex-child' WHERE conversation_id='codex-grandchild'")
    project_groups.forget()
    agent_names.forget()
    assert _ranking(store) == {"Alpha": 23}


def test_a_parent_loop_does_not_hang_and_stays_unplaced(store):
    _use(store, "loop-a", SCRATCH, 3)
    _use(store, "loop-b", SCRATCH, 4)
    with store.connect() as db:
        db.execute("UPDATE dim_source SET parent_conversation_id='loop-b' WHERE conversation_id='loop-a'")
        db.execute("UPDATE dim_source SET parent_conversation_id='loop-a' WHERE conversation_id='loop-b'")
    _session(store, "other", 1)
    agent_names.forget()
    assert _ranking(store) == {"1 folder outside projects": 7}


def test_what_no_session_knows_stays_in_the_outside_bucket_with_its_folders(store):
    _session(store, "known", 1)
    _use(store, "known", SCRATCH, 40)
    _use(store, "stranger", GONE, 9)
    ranked = queries.execute(store, _query(group_by="project", operation="ranking"))["ranking"]
    assert [(i["label"], i["value"]) for i in ranked] == [("Alpha", 40), ("1 folder outside projects", 9)]
    assert ranked[1]["filter_value"] is None and ranked[1]["detail"]["count"] == 1
    assert "/deleted" not in str(ranked) and "/elsewhere" not in str(ranked)


def test_the_folder_rule_wins_over_the_session(store):
    _session(store, "straddler", 2, working_dir=ALPHA + "/web")
    _use(store, "straddler", ALPHA + "/web", 30)
    _use(store, "straddler", SCRATCH, 5)
    assert _ranking(store) == {"Alpha": 30, "Beta": 5}


def test_group_filter_and_total_agree_on_every_answer(store):
    _session(store, "conv-a", 1, working_dir=ALPHA + "/web")
    _session(store, "conv-b", 2)
    _use(store, "conv-a", SCRATCH, 40)
    _use(store, "conv-a", ALPHA + "/web", 10)
    _use(store, "conv-b", GONE, 20)
    _use(store, "stranger", GONE, 6)
    ranked = queries.execute(store, _query(group_by="project", operation="ranking"))
    total = queries.execute(store, _query(operation="summary"))["summary"]["value"]
    assert total == 76 and sum(item["value"] for item in ranked["ranking"]) == total
    for item in ranked["ranking"]:
        if item["filter_value"]:
            filtered = queries.execute(store, _query(operation="summary", filters={"project": item["filter_value"]}))
            assert filtered["summary"]["value"] == item["value"], item["label"]
            by_conversation = queries.execute(store, _query(operation="ranking", group_by="conversation_id",
                                                            filters={"project": item["filter_value"]}))
            assert sum(i["value"] for i in by_conversation["ranking"]) == item["value"]
    timeline = queries.execute(store, _query(operation="timeline", group_by="project", resolution="hour"))
    series = {s["label"]: sum(p["value"] or 0 for p in s["points"]) for s in timeline["series"]}
    assert series == {"Alpha": 50, "Beta": 20, "1 folder outside projects": 6}
    dimension = dimensions.dimensions(store, dimension="project", filters=_query().filters,
                                   start=STAMP, end=STAMP + 60, limit=10, cursor=0)
    assert {i["label"]: i["minute_rows"] for i in dimension["items"]} == {"Alpha": 2, "Beta": 1, "1 folder outside projects": 1}
    per_conversation = queries.execute(store, _query(operation="summary", transform="per_conversation",
                                                     filters={"project": project_key(ALPHA)}))
    assert per_conversation["summary"]["value"] == 50


def test_a_session_moved_to_another_project_moves_its_usage(store):
    _session(store, "mover", 1)
    _use(store, "mover", SCRATCH, 40)
    assert _ranking(store) == {"Alpha": 40}
    with sqlite3.connect(db_path_for(store.state_dir)) as db:
        db.execute("UPDATE sessions SET project_id = 2 WHERE claude_session_uuid = 'mover'")
    project_groups.forget()
    assert _ranking(store) == {"Beta": 40}


def test_the_stats_database_and_the_answer_hold_no_folder_path(store):
    _session(store, "conv-wt", 1)
    _use(store, "conv-wt", SCRATCH, 40)
    with store.connect(readonly=True) as db:
        before = db.execute("SELECT name FROM dim_project").fetchall()
    answer = str(queries.execute(store, _query(group_by="project", operation="timeline", resolution="hour")))
    with store.connect(readonly=True) as db:
        assert db.execute("SELECT name FROM dim_project").fetchall() == before
    assert "/elsewhere" not in answer and project_groups.OTHER_GROUP == OTHER_GROUP


def _edge(store, conversation: str, kind: str, session_app_uuid: str) -> None:
    with sqlite3.connect(db_path_for(store.state_dir)) as db:
        db.execute("INSERT INTO lineage_edges VALUES ('conversation',?,'session',?,?, 'recorded', '2026-03-01T00:00:00Z')",
                   (conversation, session_app_uuid, kind))


def _bare_session(store, app_uuid: str, project_id: int | None) -> None:
    with sqlite3.connect(db_path_for(store.state_dir)) as db:
        db.execute("INSERT INTO sessions VALUES (?,NULL,?,NULL)", (app_uuid, project_id))


def test_a_conversation_carried_by_sessions_of_two_projects_stays_outside(store):
    _bare_session(store, "x", 1)
    _bare_session(store, "y", 2)
    _edge(store, "carried", "clear", "x")
    _edge(store, "carried", "switch", "y")
    _use(store, "carried", GONE, 12)
    assert _ranking(store) == {"1 folder outside projects": 12}


def test_a_clear_edge_outranks_a_fork_edge_and_a_lone_fork_edge_counts(store):
    _bare_session(store, "x", 1)
    _bare_session(store, "y", 2)
    _edge(store, "cleared", "clear", "x")
    _edge(store, "cleared", "fork", "y")
    _edge(store, "forked", "fork", "y")
    _use(store, "cleared", GONE, 10)
    _use(store, "forked", SCRATCH, 4)
    assert _ranking(store) == {"Alpha": 10, "Beta": 4}


def test_a_conversation_whose_own_session_has_no_project_is_not_placed_by_an_edge(store):
    _session(store, "owned", None)
    _bare_session(store, "z", 1)
    _edge(store, "owned", "clear", "z")
    _use(store, "owned", GONE, 8)
    _use(store, "owned:agent-q", SCRATCH, 2)
    assert _ranking(store) == {"2 folders outside projects": 10}


def test_the_signature_follows_a_changed_parent_link(store):
    _session(store, "root", 1)
    _use(store, "codex-child", SCRATCH, 5)
    first = project_groups.groups_for(store).signature()
    with store.connect() as db:
        db.execute("UPDATE dim_source SET parent_conversation_id='root' WHERE conversation_id='codex-child'")
    agent_names.forget()
    project_groups.forget()
    assert project_groups.groups_for(store).signature() != first
