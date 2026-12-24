
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from src.api import projects_service
from src.core import project_directory
from src.core.attention import codex_read_cache
from src.core.db_reuse import one_step
from src.core.read_caches.one_pass import one_pass
from src.core.sessions import theme_dotfile
from src.core.sessions.session_rows import select_sessions
from src.core.session_transcript_presence import CONVERSATION_ABSENT, CONVERSATION_PRESENT, codex_rollout_presence
from src.plugins.host import activity_log, capabilities


class _Counted(sqlite3.Cursor):

    rows = 0

    def fetchone(self) -> Any:
        _Counted.rows += 1
        return super().fetchone()

    def fetchall(self) -> List[Any]:
        found = super().fetchall()
        _Counted.rows += len(found)
        return found


class _CountedConnection(sqlite3.Connection):

    def execute(self, *args: Any) -> sqlite3.Cursor:
        return self.cursor(_Counted).execute(*args)


def _table(path: Path, rows: List[tuple]) -> sqlite3.Connection:
    conn = sqlite3.connect(path, factory=_CountedConnection)
    conn.execute('CREATE TABLE t(id INTEGER, v, "odd name")')
    conn.executemany("INSERT INTO t VALUES (?, ?, ?)", rows)
    conn.commit()
    return conn


def test_a_one_step_read_answers_what_a_plain_read_does_in_one_row(tmp_path: Path) -> None:
    values = [None, 0, -1, 2 ** 63 - 1, "", "a\"b\\c\n", "nul\x00inside", "\u00e9 \U0001f600", "null", "[1]", '{"a": 1}']
    conn = _table(tmp_path / "a.db", [(n, v, str(n)) for n, v in enumerate(values)])
    query, names = 'SELECT id, v, "odd name" FROM t WHERE id >= ? ORDER BY id DESC', ("id", "v", "odd name")
    plain = [list(row) for row in sqlite3.connect(tmp_path / "a.db").execute(query, (0,))]
    _Counted.rows = 0
    packed = one_step.fetch_rows(conn, query, (0,), names)
    assert packed == plain and [[type(v) for v in row] for row in packed] == [[type(v) for v in row] for row in plain]
    assert _Counted.rows == 1
    assert one_step.fetch_rows(conn, query, (99,), names) == []
    assert one_step.table_columns(conn, "t") == list(names) == one_step.table_columns(conn, "t", "main")
    assert one_step.table_columns(conn, "no_such_table") == [] and _Counted.rows == 5


@pytest.mark.parametrize("value", [0.1 + 0.2, 1766532345.1234567, 3.0, -0.0, 1e300, 5e-324, float("inf"), float("-inf"), float("nan")])
def test_a_float_is_answered_by_the_plain_read_with_every_digit(tmp_path: Path, value: float) -> None:
    conn = _table(tmp_path / "a.db", [(1, "text", "x"), (2, value, "y"), (3, None, "z")])
    _Counted.rows = 0
    stored = None if value != value else value
    assert repr(one_step.fetch_rows(conn, "SELECT id, v FROM t ORDER BY id", (), ("id", "v"))) == repr([[1, "text"], [2, stored], [3, None]])
    assert _Counted.rows == (1 if stored is None else 1 + 3)


def test_a_database_without_sessions_says_which_table_is_missing() -> None:
    with pytest.raises(sqlite3.OperationalError, match="no such table: sessions"):
        select_sessions(sqlite3.connect(":memory:"), None, [], [], project_join=False)


def test_a_blob_falls_back_to_the_plain_read_and_a_lock_error_does_not(tmp_path: Path) -> None:
    conn = _table(tmp_path / "a.db", [(1, b"\x00\xff", "x")])
    assert one_step.fetch_rows(conn, "SELECT id, v FROM t", (), ("id", "v")) == [[1, b"\x00\xff"]]
    conn.execute("PRAGMA busy_timeout=0")
    other = sqlite3.connect(tmp_path / "a.db", isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        one_step.fetch_rows(conn, "SELECT id, v FROM t", (), ("id", "v"))


def test_nested_projects_read_as_before_and_a_shared_parent_is_looked_at_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    base = Path(os.path.realpath(tmp_path))
    (base / "real" / "fleet" / "docker" / "api").mkdir(parents=True)
    os.symlink(base / "real", base / "alias")
    os.symlink(base / "real" / "fleet" / "docker", base / "short")
    paths = {"fleet": str(base / "alias" / "fleet"), "docker": str(base / "short"), "api": str(base / "short" / "api"),
             "same": str(base / "real" / "fleet"), "gone": str(base / "real" / "fleet" / "gone" / "x"), "bad": "/nul\x00", "dots": f"{base}/real/../real",
             "up": f"{base}/short/..", "slashes": f"/{base}/real/fleet/docker/two"}
    paths.update({f"p{n}": str(base / "many" / f"p{n}") for n in range(40)})
    real = {key: project_directory.canonical_path(path) for key, path in paths.items() if key != "bad"}
    expected = {key: sorted((o for o, root in real.items() if root != mine and mine.startswith(root + "/")), key=lambda o: -len(real[o]))
                for key, mine in real.items()}
    looked: List[str] = []
    lstat = os.lstat
    monkeypatch.setattr(os, "lstat", lambda path, **kw: looked.append(str(path)) or lstat(path, **kw))
    found = project_directory.enclosing_projects(paths)
    assert found == {key: parents for key, parents in expected.items() if parents}
    assert found["api"] == ["docker", "fleet", "same", "dots", "up"]
    assert looked.count(str(base / "many")) == 1


def test_a_plugins_project_reads_never_build_the_whole_project_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"id": 1, "name": "a", "path": "/x"}, {"id": 2, "name": "b", "path": "/x/y"}, {"id": None, "name": "c", "path": "/z"}, {"id": 3, "name": "d", "path": ""}]
    monkeypatch.setattr(projects_service, "current_view", lambda *a, **k: SimpleNamespace(projects=rows, degraded=False, detail=None, message=None))
    monkeypatch.setattr(projects_service, "views_to_responses", lambda *a: pytest.fail("built every project's full answer"))
    reader = capabilities.Projects()
    assert reader.list() == [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "d"}]
    assert reader.enclosing() == {"2": ["1"]}


def test_one_activity_row_is_one_statement_and_only_the_same_call_folds(tmp_path: Path) -> None:
    now = [1000.0]
    log = activity_log.ActivityLog(tmp_path, clock=lambda: now[0])

    def call(plugin: str, method: str, size: int = 1, **more: Any) -> None:
        log.record(plugin, method=method, permission="p", size=size, **more)

    call("one", "list")
    statements: List[str] = []
    conn = activity_log._RECORD_CONNECTIONS.get(tmp_path / "cplugs" / "activity.db")
    conn.set_trace_callback(statements.append)
    call("one", "rows")
    assert len(statements) == 1
    call("two", "rows")
    call("one", "rows", size=4)
    call("one", "rows", target="s")
    call("one", "rows")
    now[0] += activity_log.COALESCE_SECONDS + 1
    call("one", "rows")
    assert [(r["method"], r["target"], r["count"], r["bytes"]) for r in log.recent("one")] == [
        ("rows", "", 1, 1), ("rows", "", 1, 1), ("rows", "s", 1, 1), ("rows", "", 2, 5), ("list", "", 1, 1)]
    assert [r["count"] for r in log.recent("two")] == [1]


def test_a_call_on_the_event_loop_gives_up_on_a_locked_activity_file(tmp_path: Path) -> None:
    log = activity_log.ActivityLog(tmp_path)
    log.record("one", method="first", permission="p", hot=True)
    holder = sqlite3.connect(tmp_path / "cplugs" / "activity.db", isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    log.record("one", method="dropped", permission="p", hot=True)
    waited = time.monotonic() - started
    holder.execute("ROLLBACK")
    log.record("one", method="last", permission="p", hot=True)
    assert waited < activity_log.BUSY_S / 2 and [r["method"] for r in log.recent("one")] == ["last", "first"]


def test_one_pass_looks_at_the_codex_folder_once_and_the_next_pass_sees_a_new_rollout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    codex_read_cache.clear()
    day = tmp_path / "sessions" / "2026" / "12" / "23"
    day.mkdir(parents=True)
    ids = [f"019a0000-0000-7000-8000-0000000000{n:02d}" for n in range(20)]
    looks: Dict[str, int] = {}
    stat = os.stat
    monkeypatch.setattr(os, "stat", lambda path, **kw: looks.update({str(path): looks.get(str(path), 0) + 1}) or stat(path, **kw))

    def outcomes() -> List[str]:
        return [codex_rollout_presence(uuid, codex_home=str(tmp_path)).outcome for uuid in ids]

    with one_pass():
        outcomes()
        looks.clear()
        assert outcomes() == [CONVERSATION_ABSENT] * 20 and looks == {}
        (day / f"rollout-2026-12-23T00-00-00-{ids[3]}.jsonl").write_text("{}\n")
    expected = [CONVERSATION_PRESENT if n == 3 else CONVERSATION_ABSENT for n in range(20)]
    with one_pass():
        assert outcomes() == expected
    (day / f"rollout-2026-12-23T00-00-01-{ids[4]}.jsonl").write_text("{}\n")
    assert codex_rollout_presence(ids[4], codex_home=str(tmp_path)).outcome == CONVERSATION_PRESENT
    codex_read_cache.clear()


def test_a_sleeping_rows_theme_is_read_without_resolving_its_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "real"
    folder.mkdir()
    os.symlink(folder, tmp_path / "alias")
    theme_dotfile.write_project_theme(folder, "metal")
    spellings = [str(folder), str(tmp_path / "alias")]
    assert [theme_dotfile.read_project_theme_cached(p) for p in spellings] == ["metal", "metal"]
    looked: List[str] = []
    lstat = os.lstat
    monkeypatch.setattr(os, "lstat", lambda path, **kw: looked.append(str(path)) or lstat(path, **kw))
    assert [theme_dotfile.read_project_theme_cached(p) for p in spellings] == ["metal", "metal"] and looked == []
    theme_dotfile.write_project_theme(folder, "slate")
    assert [theme_dotfile.read_project_theme_cached(p) for p in spellings] == ["slate", "slate"]
    theme_dotfile.write_project_theme(folder, None)
    assert [theme_dotfile.read_project_theme_cached(p) for p in [*spellings, None, "", str(tmp_path / "none")]] == [None] * 5
