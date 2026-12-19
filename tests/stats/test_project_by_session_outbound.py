from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from src.core.db import db_path_for
from src.core.pack.globalsync import mesh_telemetry
from src.core.stats import agent_names, config, project_groups, rollup
from src.core.stats.plugin.extract import project_key
from src.core.stats.store import StatsStore
from tests.stats import seed

USAGE = "INSERT INTO minute_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"


def _world(tmp_path: Path) -> StatsStore:
    store = StatsStore(tmp_path)
    store.initialize()
    config.ensure_schema(store)
    with sqlite3.connect(db_path_for(tmp_path)) as db:
        db.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT, raw_path TEXT, display_name TEXT, "
                   "archived_at TEXT, air_gap INTEGER NOT NULL DEFAULT 0, pack_state TEXT NOT NULL DEFAULT 'home', "
                   "home_install_id TEXT, moved_to_install_id TEXT)")
        db.executemany("INSERT INTO projects (id, root, raw_path, display_name, air_gap) VALUES (?,?,?,?,?)",
                       [(1, "/work/open", "/work/open", "Open", 0), (2, "/work/secret", "/work/secret", "Secret", 1)])
        db.execute("CREATE TABLE sessions (session_uuid TEXT, claude_session_uuid TEXT, project_id INTEGER, working_dir TEXT)")
        db.executemany("INSERT INTO sessions VALUES (?,?,?,?)", [
            ("s1", "c-open", 1, "/work/open"), ("s2", "c-secret", 2, "/work/secret"), ("s3", "c-wt", 2, "/elsewhere/wt")])
    stamp = int(time.time() // 60) * 60 - 60
    with store.connect() as db:
        for conversation, folder, tokens in (("c-wt", "/elsewhere/wt", 500), ("c-open", "/work/open", 50)):
            seed.execute(db, USAGE, (stamp, "local", "claude", conversation, project_key(folder), "opus", "session",
                                     tokens, 0, 0, 0, 100, "v1", 1, 1, 0, "ok"))
    project_groups.forget()
    rollup.forget_index()
    agent_names.forget()
    return store


def test_pack_telemetry_never_names_an_air_gapped_project(tmp_path: Path):
    store = _world(tmp_path)
    _vitals, hot, _agents = mesh_telemetry._collect_stats_sections(store, time.time(), None)
    by_conversation = {h["conversation_id"]: h["project"] for h in hot}
    assert by_conversation["c-wt"] == "wt" and "Secret" not in str(hot)
    assert by_conversation["c-open"] == "Open"


def test_a_label_for_a_peer_only_uses_a_conversation_placement_the_peer_may_see(tmp_path: Path):
    store = _world(tmp_path)
    groups = project_groups.groups_for(store)
    key = project_key("/elsewhere/wt")
    assert groups.conversation_label(key, "c-wt") == "Secret"
    assert groups.conversation_label(key, "c-wt", allowed=frozenset({key})) == "wt"
    assert groups.conversation_label(project_key("/work/open"), "c-open", allowed=frozenset({key})) == "Open"
