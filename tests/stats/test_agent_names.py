from __future__ import annotations

import sqlite3
import time

import pytest

from src.core.db import db_path_for
from src.core.stats import agent_names, config, live_view, queries
from src.core.stats.store import StatsStore
from src.models.stats import QueryRequest
from tests.stats import seed

NOW = 1_800_000_000 // 60 * 60


@pytest.fixture
def store(tmp_path):
    value = StatsStore(tmp_path)
    value.initialize()
    config.ensure_schema(value)
    app = sqlite3.connect(db_path_for(tmp_path))
    app.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, claude_session_uuid TEXT, title TEXT, tmux_name TEXT)")
    app.executemany("INSERT INTO sessions (claude_session_uuid, title, tmux_name) VALUES (?,?,?)", [
        ("aaa", "api work", "carnivore_x1"), ("bbb", None, "carnivore_docs"), ("ccc", "  ", "cloude_old")])
    app.commit()
    app.close()
    agent_names.forget()
    with value.connect() as db:
        rows = [(NOW - 60 * m, "local", "claude", conv, "/p", "opus", kind, 10, 0, 0, 0, None, None, 1, 0, 1, "ok")
                for m in range(0, 3) for conv, kind in (("aaa", "session"), ("aaa:agent-1", "subagent"), ("bbb", "session"), ("ccc", "session"), ("zzz", "session"))]
        seed.executemany(db, "INSERT INTO minute_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return value


def _timeline(top_n: int):
    return QueryRequest.model_validate({
        "metric": "total_tokens", "operation": "timeline", "group_by": "conversation_id", "top_n": top_n,
        "from": "2027-01-15T07:00:00Z", "to": "2027-01-15T09:00:00Z", "resolution": "hour"})


def test_lines_are_named_subagents_fold_and_the_rest_is_other(store):
    full = queries.execute(store, _timeline(10))
    labels = {s["label"]: sum(p["value"] or 0 for p in s["points"]) for s in full["series"]}
    assert labels == {"api work": 60, "docs": 30, "old": 30, "unnamed agent": 30}
    assert not any(s["label"] in ("aaa", "bbb", "ccc", "zzz") for s in full["series"])
    capped = queries.execute(store, _timeline(2))
    assert [s["label"] for s in capped["series"]] == ["api work", "docs", "Other"]
    assert sum(p["value"] or 0 for p in capped["series"][2]["points"]) == 60


def test_live_list_is_five_minute_rate_by_name_highest_first(store):
    answer = live_view.live_v2(store, now=NOW + 5)
    assert answer["agents_5m"][0] == {"conversation_id": "aaa", "name": "api work", "tokens": 60, "tokens_per_minute": 12.0}
    assert [a["name"] for a in answer["agents_5m"]] == ["api work", "docs", "old", "unnamed agent"]
    quiet = live_view.live_v2(store, now=NOW + 30 * 60)
    assert quiet["agents_5m"] == []


def test_peer_rollup_names_resolve_without_names_stay_unnamed_and_local_wins(store, monkeypatch):
    from src.core.federation import peer_hosts
    from src.core.pack.rollup_import import store as rstore
    from src.core.pack.rollup_import.ddl import apply_v89, apply_v103, apply_v107, apply_v108

    monkeypatch.setattr(peer_hosts, "get", lambda conn, peer: object())
    app = sqlite3.connect(db_path_for(store.state_dir))
    apply_v89(app)
    apply_v103(app)
    apply_v107(app)
    apply_v108(app)
    app.commit()
    usage = [["opus", "p" * 24, 1, 0, 0, 2, 3, 1, 1]]

    def group(cid, **extra):
        return {"conversation_id": cid, "hour": 3600, "usage": usage, "counters": [], **extra}

    rstore.apply_page(app, "iid-studio", [group("peer1", agent_name="nostromo api"), group("peer1:agent-2", agent_name="nostromo api"),
                                        group("peer2"), group("aaa", agent_name="peer says otherwise")])
    app.close()
    agent_names.forget()
    names = agent_names.names_for(store)
    assert names["peer1"] == "nostromo api" and "peer2" not in names
    assert names["aaa"] == "api work"
    assert "peer1" not in agent_names.local_names(store)


def test_external_harness_names_resolve_and_fold_subagents_in_timeline_and_live(tmp_path):
    import json

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    store = StatsStore(state_dir)
    store.initialize()
    config.ensure_schema(store)

    app = sqlite3.connect(db_path_for(state_dir))
    app.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, session_uuid TEXT, claude_session_uuid TEXT, title TEXT, tmux_name TEXT)")
    app.execute("CREATE TABLE session_conversations (id INTEGER PRIMARY KEY, session_uuid TEXT, conversation_id TEXT)")
    app.execute("INSERT INTO sessions VALUES (1, 'su-1', 'cur-1', 'Carnivore Owned', 'carnivore_owned')")
    app.execute("INSERT INTO session_conversations VALUES (1, 'su-1', 'old-rot-1')")
    app.commit()
    app.close()

    codex_home = tmp_path / ".codex"
    codex_sess = codex_home / "sessions" / "2026" / "12" / "04"
    codex_sess.mkdir(parents=True)
    codex_root = codex_sess / "rollout-codex-root.jsonl"
    codex_sub = codex_sess / "rollout-codex-sub.jsonl"
    codex_root.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": "/tmp/polymail"}}) + "\n", encoding="utf-8")
    codex_sub.write_text("{}\n", encoding="utf-8")
    (codex_home / "session_index.jsonl").write_text(
        json.dumps({"id": "codex-root", "thread_name": "Draft name"}) + "\n"
        + json.dumps({"id": "codex-root", "thread_name": "Build a Rust Polymail prototype"}) + "\n"
        + json.dumps({"id": "cur-1", "thread_name": "Must not override Carnivore"}) + "\n",
        encoding="utf-8",
    )

    agy_home = tmp_path / ".gemini" / "antigravity-cli"
    agy_root_log = agy_home / "brain" / "agy-root" / ".system_generated" / "logs" / "transcript.jsonl"
    agy_sub_log = agy_home / "brain" / "agy-sub" / ".system_generated" / "logs" / "transcript.jsonl"
    agy_root_log.parent.mkdir(parents=True)
    agy_sub_log.parent.mkdir(parents=True)
    agy_root_log.write_text("{}\n", encoding="utf-8")
    agy_sub_log.write_text("{}\n", encoding="utf-8")
    agy_db = sqlite3.connect(agy_home / "conversation_summaries.db")
    agy_db.execute("CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT, agent_name TEXT, preview TEXT, workspace_uris TEXT, parent_conversation_id TEXT)")
    agy_db.executemany("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?)", [
        ("agy-root", "Cv-Stats", "", "", '["file:///Users/alice/cloudecode"]', ""),
        ("agy-sub", "", "research", "", '["file:///Users/alice/cloudecode"]', "agy-root"),
    ])
    agy_db.commit()
    agy_db.close()

    claude_dir = tmp_path / ".claude" / "projects" / "-Users-alice-cloudecode"
    claude_dir.mkdir(parents=True)
    claude_file = claude_dir / "claude-ext.jsonl"
    claude_file.write_text(json.dumps({"type": "custom-title", "customTitle": "Question Forms"}) + "\n", encoding="utf-8")

    with store.connect() as db:
        db.executemany(
            "INSERT INTO plugin_cursors (path, conversation_id, family, file_kind, offset, lines, inherit_state, inherited_start, inherited_end, updated_at) "
            "VALUES (?,?,?,?,0,1,'{}',0,0,0.0)",
            [
                (str(codex_root), "codex-root", "codex", "session"),
                (str(codex_sub), "codex-sub", "codex", "subagent"),
                (str(agy_root_log), "agy-root", "agy", "session"),
                (str(agy_sub_log), "agy-sub", "agy", "subagent"),
                (str(claude_file), "claude-ext", "claude", "session"),
            ],
        )
        rows = [
            (NOW, "local", "codex", "codex-root", "/p", "gpt-5", "session", 100, 0, 0, 0, None, None, 1, 0, 1, "ok"),
            (NOW, "local", "codex", "codex-sub", "/p", "gpt-5", "subagent", 50, 0, 0, 0, None, None, 1, 0, 1, "ok"),
            (NOW, "local", "antigravity", "agy-root", "/p", "gemini", "session", 40, 0, 0, 0, None, None, 1, 0, 1, "ok"),
            (NOW, "local", "antigravity", "agy-sub", "/p", "gemini", "subagent", 20, 0, 0, 0, None, None, 1, 0, 1, "ok"),
            (NOW, "local", "claude", "claude-ext", "/p", "opus", "session", 30, 0, 0, 0, None, None, 1, 0, 1, "ok"),
            (NOW, "local", "claude", "old-rot-1", "/p", "opus", "session", 15, 0, 0, 0, None, None, 1, 0, 1, "ok"),
            (NOW, "local", "claude", "cur-1", "/p", "opus", "session", 10, 0, 0, 0, None, None, 1, 0, 1, "ok"),
        ]
        seed.executemany(db, "INSERT INTO minute_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        db.execute("UPDATE dim_source SET parent_conversation_id = 'codex-root' WHERE conversation_id = 'codex-sub'")

    agent_names.forget()
    full = queries.execute(store, _timeline(10))
    labels: dict[str, int] = {}
    for s in full["series"]:
        labels[s["label"]] = labels.get(s["label"], 0) + sum(p["value"] or 0 for p in s["points"])
    assert labels == {
        "Codex: Build a Rust Polymail prototype": 150,
        "Antigravity: Cv-Stats": 60,
        "Claude: Question Forms": 30,
        "Carnivore Owned": 25,
    }
    assert agent_names.UNNAMED not in labels

    live = live_view.live_v2(store, now=NOW + 5)["agents_5m"]
    live_by_name: dict[str, int] = {}
    for a in live:
        live_by_name[a["name"]] = live_by_name.get(a["name"], 0) + a["tokens"]
    assert live_by_name["Codex: Build a Rust Polymail prototype"] == 150
    assert live_by_name["Antigravity: Cv-Stats"] == 60
    assert live_by_name["Claude: Question Forms"] == 30
    assert live_by_name["Carnivore Owned"] == 25
    assert agent_names.UNNAMED not in live_by_name


def test_external_names_never_use_raw_prompt_text(tmp_path):
    import json

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    store = StatsStore(state_dir)
    store.initialize()
    config.ensure_schema(store)

    app = sqlite3.connect(db_path_for(state_dir))
    app.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, session_uuid TEXT, claude_session_uuid TEXT, title TEXT, tmux_name TEXT)")
    app.commit()
    app.close()

    agy_home = tmp_path / ".gemini" / "antigravity-cli"
    agy_ids = ("agy-plan", "agy-zombie", "agy-no-ws", "agy-prompt-title")
    agy_logs = {}
    for cid in agy_ids:
        p = agy_home / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        p.parent.mkdir(parents=True)
        p.write_text("{}\n", encoding="utf-8")
        agy_logs[cid] = p
    agy_db = sqlite3.connect(agy_home / "conversation_summaries.db")
    agy_db.execute("CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT, agent_name TEXT, preview TEXT, workspace_uris TEXT, parent_conversation_id TEXT)")
    agy_db.executemany("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?)", [
        ("agy-plan", "", "", "/plan Your sole assignment is to revise this scene module.", '["file:///Users/alice/dispatch/sculpt219/tabby"]', ""),
        ("agy-zombie", "", "", "Carnivore detected sustained pegged CPU on this computer.", '["file:///Users/alice"]', ""),
        ("agy-no-ws", "", "", "/plan Orphan prompt with no workspace", "", ""),
        ("agy-prompt-title", "/plan Do not leak this prompt title", "", "", '["file:///Users/alice/dispatch/redwall218/merlot"]', ""),
    ])
    agy_db.commit()
    agy_db.close()

    codex_home = tmp_path / ".codex"
    codex_sess = codex_home / "sessions" / "2026" / "12" / "20"
    codex_sess.mkdir(parents=True)
    codex_prompt_log = codex_sess / "rollout-prompt.jsonl"
    codex_named_log = codex_sess / "rollout-named.jsonl"
    codex_prompt_log.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": "/tmp/my-project"}}) + "\n", encoding="utf-8")
    codex_named_log.write_text("{}\n", encoding="utf-8")
    codex_db = sqlite3.connect(codex_home / "state_5.sqlite")
    codex_db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, name TEXT, title TEXT, cwd TEXT)")
    codex_db.executemany("INSERT INTO threads VALUES (?,?,?,?)", [
        ("codex-prompt", None, "Read /Users/alice/notes.md and fix everything", "/Users/alice/my-project"),
        ("codex-named", "Compare document alignment", "# Files mentioned by the user:\n...", "/Users/alice/docs"),
    ])
    codex_db.commit()
    codex_db.close()

    with store.connect() as db:
        db.executemany(
            "INSERT INTO plugin_cursors (path, conversation_id, family, file_kind, offset, lines, inherit_state, inherited_start, inherited_end, updated_at) "
            "VALUES (?,?,?,?,0,1,'{}',0,0,0.0)",
            [
                (str(agy_logs["agy-plan"]), "agy-plan", "agy", "session"),
                (str(agy_logs["agy-zombie"]), "agy-zombie", "agy", "session"),
                (str(agy_logs["agy-no-ws"]), "agy-no-ws", "agy", "session"),
                (str(agy_logs["agy-prompt-title"]), "agy-prompt-title", "agy", "session"),
                (str(codex_prompt_log), "codex-prompt", "codex", "session"),
                (str(codex_named_log), "codex-named", "codex", "session"),
            ],
        )

    agent_names.forget()
    names = agent_names.names_for(store)
    assert names["agy-plan"] == "Antigravity: tabby"
    assert names["agy-zombie"] == "Antigravity: alice"
    assert "agy-no-ws" not in names
    assert names["agy-prompt-title"] == "Antigravity: merlot"
    assert names["codex-prompt"] == "Codex: my-project"
    assert names["codex-named"] == "Codex: Compare document alignment"


