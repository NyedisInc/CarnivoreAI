
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from src.core.db import connect
from src.core.session_instance_index import build_instance_index
from src.core.sessions.attachable_project import stamp_project
from src.models.adopt import AttachableSession
from tests.layouts_helpers import migrated

SOCKET, NAME, EPOCH = "carnivore", "carnivore_worker", 1790000300


def _seed(conn: sqlite3.Connection, *, with_project: bool) -> int:
    project_id = 0
    if with_project:
        project_id = int(conn.execute(
            "INSERT INTO projects (root, raw_path, display_name, source, created_at, updated_at) "
            "VALUES ('/p/api', '/p/api', 'api-service', 'manual', 'n', 'n')").lastrowid)
    conn.execute(
        "INSERT INTO sessions (session_uuid, tmux_socket, tmux_name, tmux_created_epoch, origin, "
        "lifecycle, project_id, created_at, updated_at) "
        "VALUES ('u1', ?, ?, ?, 'created', 'stopped', ?, 'n', 'n')",
        (SOCKET, NAME, EPOCH, project_id or None))
    conn.commit()
    return project_id


def test_the_index_identity_carries_the_project_binding(tmp_path: Path) -> None:
    with closing(connect(migrated(tmp_path / "state"), create=False)) as conn:
        pid = _seed(conn, with_project=True)
        got = build_instance_index(conn, socket=SOCKET, names=[NAME]).identity(NAME, EPOCH)
    assert got is not None
    assert got["project_id"] == pid
    assert got["project_name"] == "api-service"


def test_a_row_with_no_project_answers_none_not_a_guess(tmp_path: Path) -> None:
    with closing(connect(migrated(tmp_path / "state"), create=False)) as conn:
        _seed(conn, with_project=False)
        got = build_instance_index(conn, socket=SOCKET, names=[NAME]).identity(NAME, EPOCH)
    assert got is not None and got["project_id"] is None and got["project_name"] is None


def test_stamp_project_sets_both_keys_and_none_for_an_external_instance() -> None:
    row: dict = {}
    stamp_project(row, {"project_id": 7, "project_name": "api-service"})
    assert (row["project_id"], row["project_name"]) == (7, "api-service")
    external: dict = {}
    stamp_project(external, None)
    assert external == {"project_id": None, "project_name": None}


def test_the_attachable_response_model_keeps_the_project_fields() -> None:
    dumped = AttachableSession(
        name=NAME, created_by_cloude=True, created_at_epoch=EPOCH, window_count=1, project_id=7, project_name="api-service",
    ).model_dump()
    assert dumped["project_id"] == 7 and dumped["project_name"] == "api-service"


def test_list_attachable_sessions_stamps_the_project_on_a_dead_pane(monkeypatch, tmp_path: Path) -> None:
    from tests.test_s9_recent_and_pills import _manager, _ProbeBackend, _row

    with closing(connect(migrated(tmp_path / "state"), create=False)) as conn:
        pid = _seed(conn, with_project=True)
        index = build_instance_index(conn, socket=SOCKET, names=[NAME])
    mgr = _manager(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "src.core.session_manager.build_backend",
        lambda *a, **k: _ProbeBackend([_row(name=NAME, epoch=EPOCH)]),
    )
    monkeypatch.setattr(mgr, "_instance_index_for_listing", lambda **k: index)
    monkeypatch.setattr(mgr, "_detect_agent_type_from_pane", lambda *, socket, name: None)
    listing = mgr.list_attachable_sessions()
    assert listing.ok and listing.sessions[0]["project_id"] == pid
    assert listing.sessions[0]["project_name"] == "api-service"
