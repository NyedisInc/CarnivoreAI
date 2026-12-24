
from __future__ import annotations

import pytest

from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.db_models import SESSION_LIFECYCLE_STOPPED
from src.core.session_roles.read import PORT
from src.plugins.sdk import ports
from tests.lifecycle_helpers import add_row
from tests.s7_helpers import insert_project


class RecordingPort:

    def __init__(self, leads) -> None:
        self.leads, self.handed, self.checked = set(leads), [], 0

    async def holds_lead(self, session_key: str) -> bool:
        return session_key in self.leads

    async def hand_over_lead(self, app_state, archived_key, ranked):
        self.handed.append((archived_key, list(ranked)))
        return ranked[0] if ranked else None

    async def check_gone(self, app_state=None, roster=None) -> bool:
        self.checked += 1
        return False


def _client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.auth import require_auth
    from src.api.peer_auth import require_peer_sessions
    from src.api.routes import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: True
    app.dependency_overrides[require_peer_sessions] = lambda: True
    return TestClient(app)


def _put(conn, uuid: str, project: int, epoch: int, *, lifecycle: str = "running", source=None, worked=None) -> None:
    add_row(conn, uuid=uuid, name=f"carnivore_{uuid}", epoch=epoch, lifecycle=lifecycle)
    conn.execute("UPDATE sessions SET project_id = ?, last_work_at = ?, lifecycle_source = COALESCE(?, lifecycle_source) WHERE session_uuid = ?",
                 (project, worked, source, uuid))


@pytest.fixture()
def world(monkeypatch, tmp_path):
    from src.api.session_records_routes import settings

    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: tmp_path)
    ensure_db_migrated(tmp_path, 4, "test")
    conn = connect(db_path_for(tmp_path), create=True)
    try:
        fleet = insert_project(conn, "/fleet", "Fleet")
        solo = insert_project(conn, "/solo", "Solo")
        _put(conn, "lead", fleet, 1, lifecycle=SESSION_LIFECYCLE_STOPPED, source="closed_by_user", worked="2026-12-01T00:00:00")
        _put(conn, "old", fleet, 2, worked="2026-12-02T00:00:00")
        _put(conn, "recent", fleet, 3, lifecycle=SESSION_LIFECYCLE_STOPPED, source="slept_by_user", worked="2026-12-10T00:00:00")
        _put(conn, "only", solo, 4, lifecycle=SESSION_LIFECYCLE_STOPPED, source="closed_by_user")
        conn.commit()
    finally:
        conn.close()
    return tmp_path, {"Fleet": fleet, "Solo": solo}


@pytest.fixture()
def port():
    recording = RecordingPort({"lead", "only"})
    ports.register(PORT, recording)
    yield recording
    ports.unregister(PORT)


def _archived(state, uuid: str):
    conn = connect(db_path_for(state), create=False)
    try:
        return conn.execute("SELECT archived_at FROM sessions WHERE session_uuid = ?", (uuid,)).fetchone()[0]
    finally:
        conn.close()


def test_archiving_the_lead_hands_the_seat_to_the_most_recently_used_other_session(world, port):
    state, _projects = world
    answer = _client().delete("/api/v1/sessions/records/lead")
    assert answer.status_code == 200 and _archived(state, "lead")
    assert port.handed == [("lead", ["recent", "old"])]


def test_the_only_session_holding_the_seat_is_refused_with_the_project_named(world, port):
    state, projects = world
    answer = _client().delete("/api/v1/sessions/records/only")
    assert answer.status_code == 409
    detail = answer.json()["detail"]
    assert detail["code"] == "last_session_lead" and detail["project"] == "Solo" and detail["project_id"] == projects["Solo"]
    assert set(detail["choices"]) == {"archive_project", "sleep_instead", "archive_anyway"}
    assert _archived(state, "only") is None and port.handed == []


def test_archive_anyway_archives_only_the_session(world, port):
    state, projects = world
    answer = _client().delete("/api/v1/sessions/records/only", params={"lead_choice": "archive_anyway"})
    assert answer.status_code == 200 and _archived(state, "only")
    conn = connect(db_path_for(state), create=False)
    try:
        assert conn.execute("SELECT archived_at FROM projects WHERE id = ?", (projects["Solo"],)).fetchone()[0] is None
    finally:
        conn.close()


def test_archive_project_archives_the_project_and_its_session(world, port):
    state, projects = world
    answer = _client().delete("/api/v1/sessions/records/only", params={"lead_choice": "archive_project"})
    assert answer.status_code == 200
    conn = connect(db_path_for(state), create=False)
    try:
        assert conn.execute("SELECT archived_at FROM projects WHERE id = ?", (projects["Solo"],)).fetchone()[0] is not None
    finally:
        conn.close()
    assert _archived(state, "only")


def test_sleep_instead_leaves_the_session_on_its_lists(world, port):
    state, _projects = world
    answer = _client().delete("/api/v1/sessions/records/only", params={"lead_choice": "sleep_instead"})
    assert answer.status_code == 200 and _archived(state, "only") is None


def test_an_unknown_choice_is_refused(world, port):
    assert _client().delete("/api/v1/sessions/records/only", params={"lead_choice": "nuke"}).status_code == 400


def test_a_last_session_that_holds_no_seat_archives_without_a_question(world):
    state, _projects = world
    ports.register(PORT, RecordingPort(set()))
    try:
        assert _client().delete("/api/v1/sessions/records/only").status_code == 200
    finally:
        ports.unregister(PORT)
    assert _archived(state, "only")


def test_killing_an_asleep_session_hands_over_and_guards_the_same_way(world, port):
    state, _projects = world
    assert _client().delete("/api/v1/sessions/recent/asleep").status_code == 200
    assert port.handed == [("recent", ["old"])] and _archived(state, "recent")
    conn = connect(db_path_for(state), create=False)
    try:
        conn.execute("UPDATE sessions SET lifecycle_source = 'slept_by_user' WHERE session_uuid = 'only'")
        conn.commit()
    finally:
        conn.close()
    refused = _client().delete("/api/v1/sessions/only/asleep")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "last_session_lead" and _archived(state, "only") is None
