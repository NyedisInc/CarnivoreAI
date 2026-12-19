
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from src.core.pipeline import contract as C
from src.core.pipeline import plugin_db
from src.core.timeline import index, model, plugin
from tests.python.timeline.test_cold_index import CONV, _appended, _record, _write


def _seed_v1(path: Path) -> None:
    v1 = dataclasses.replace(plugin.TIMELINE, schema_version=1)
    conn = plugin_db.open_db(path.parent, v1, path=path)
    conn.execute("INSERT INTO convs (conv, family) VALUES ('c1', 'claude')")
    conn.execute("INSERT INTO files (conv_id, real_path, file_key, file_kind, indexed_to) VALUES (1, '/x', 'main', 'conversation', 99)")
    conn.execute("INSERT INTO turns (conv_id, file_id, turn, start_off, end_off) VALUES (1, 1, 5, 0, 5)")
    conn.execute(f"INSERT INTO {C.CURSORS_TABLE} (path, conversation_id, family, file_kind, offset, lines, inherit_state, "
                 "inherited_start, inherited_end, updated_at) VALUES ('/x', 'c1', 'claude', 'conversation', 99, 1, 'none', 0, 0, 0)")
    conn.close()


def test_a_v1_index_starts_over_and_the_versions_move_together(tmp_path: Path) -> None:
    assert plugin.TIMELINE.schema_version == index.SCHEMA_VERSION == model.SCHEMA_VERSION == 9
    db = tmp_path / "timeline.db"
    _seed_v1(db)
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert conn.execute(f"SELECT COUNT(*) FROM {C.CURSORS_TABLE}").fetchone()[0] == 0
        assert plugin_db.meta(conn, C.META_SCHEMA_VERSION) in ("9", 9)
    finally:
        conn.close()


def test_a_migrate_that_raises_rolls_the_start_over_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    db = tmp_path / "timeline.db"
    _seed_v1(db)
    monkeypatch.setattr(index, "_TABLES", index._TABLES + ("THIS IS NOT SQL",))
    with pytest.raises(plugin_db.PluginUnavailable):
        plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    monkeypatch.undo()
    v1 = dataclasses.replace(plugin.TIMELINE, schema_version=1)
    conn = plugin_db.open_db(tmp_path, v1, path=db)
    try:
        assert plugin_db.meta(conn, C.META_SCHEMA_VERSION) in ("1", 1)
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
        assert conn.execute(f"SELECT COUNT(*) FROM {C.CURSORS_TABLE}").fetchone()[0] == 1
    finally:
        conn.close()


def test_a_replay_after_the_bump_rebuilds_the_rows_from_the_transcript(tmp_path: Path) -> None:
    db = tmp_path / "timeline.db"
    _seed_v1(db)
    transcript = tmp_path / f"{CONV}.jsonl"
    data = _write(transcript, [
        _record("user", 1, message={"role": "user", "content": "<command-message>x</command-message>\n<command-name>/c</command-name>"}),
        _record("assistant", 2, message={"role": "assistant", "model": "m", "id": "m1", "stop_reason": "end_turn",
                                         "content": [{"type": "text", "text": "reply"}]}),
    ])
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
        plugin.TIMELINE.on_events(conn, (_appended(transcript, data),))
        rows = conn.execute("SELECT turn, origin, plain, replies, end_kind FROM turns").fetchall()
        assert [(r[1], r[2], r[3], r[4]) for r in rows] == [("other_tag", 0, 1, "normal")]
        assert 5 not in [r[0] for r in rows]
        assert conn.execute("SELECT indexed_to FROM files").fetchone()[0] == len(data)
    finally:
        conn.close()
