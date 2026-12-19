
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

from src.api import session_records_routes, sessions_data_routes
from src.api.auth import require_auth
from src.config import settings
from src.core.mcp import tools
from src.core.mcp.caller import AgentCaller
from src.core.sessions_data import build, service, sources
from src.main import app
from src.models.records import SessionRecord
from src.plugins.sdk import ports, session_data
from src.plugins.sdk.session_data import SaveSessionData, SaveSessionFacts
from tests.s7_helpers import migrated_connection

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
DAYS_AGO = lambda n: (NOW.timestamp() - n * 86400)  # noqa: E731


def rec(uuid: str, *, origin: str = "created", swarm: Optional[int] = None, lifecycle: str = "stopped", asleep: bool = False, closed: bool = False, project: Optional[int] = 1, name: Optional[str] = "alpha",
        last_work: Optional[str] = "2026-12-01T12:00:00+00:00", offloaded: Optional[bool] = None, host: Optional[str] = None, title: Optional[str] = None) -> SessionRecord:
    return SessionRecord(session_uuid=uuid, origin=origin, owned=True, lifecycle=lifecycle, project_attribution="explicit", asleep=asleep, closed=closed, project_id=project,
                         project_name=name, created_at="2026-11-01T08:00:00+00:00", last_work_at=last_work, offloaded=offloaded, host_key=host, title=title or f"t-{uuid}", swarm_agent_id=swarm)


def facts(uuid: str, **kw: Any) -> SaveSessionFacts:
    return SaveSessionFacts(uuid, **kw)


def run(records, save=None, agents=frozenset(), raw=None, projects=None, reason=None):
    return build.build(records, raw or {}, save, agents, projects if projects is not None else {1: "alpha", 2: "empty one"}, NOW, reason)


def by_uuid(answer) -> Dict[str, Any]:
    return {r.session_uuid: r for p in answer.projects for r in p.sessions}


def test_each_state_is_named_and_idle_days_count_from_the_newest_sign_of_life() -> None:
    rows = by_uuid(run([rec("a", lifecycle="running"), rec("b", asleep=True), rec("c", closed=True), rec("d", lifecycle="unknown")]))
    assert [rows[u].state for u in "abcd"] == ["live", "asleep", "closed", "unknown"]
    assert rows["b"].idle_days == pytest.approx(2.0)
    seen = rec("e", last_work="2026-11-01T00:00:00+00:00").model_copy(update={"last_seen_running_at": "2026-12-03T06:00:00+00:00"})
    assert by_uuid(run([seen]))["e"].idle_days == pytest.approx(0.25)


def test_offloaded_rows_the_records_omit_keep_their_own_project_and_times_from_the_save_snapshot() -> None:
    week = 7 * 86400
    save = SaveSessionData({
        "X": facts("X", title="x title", project="beta", project_id=2, backup="covered", offload_state="offloaded", offloaded_at=DAYS_AGO(3), hold_until=DAYS_AGO(3) + week, offloaded_bytes=900,
                   created_epoch=DAYS_AGO(60), last_active_epoch=DAYS_AGO(50)),
        "Y": facts("Y", title="y title", project="alpha", project_id=1, backup="covered", offload_state="offloaded", offloaded_at=DAYS_AGO(4), offloaded_bytes=400, created_epoch=DAYS_AGO(90), last_active_epoch=DAYS_AGO(80)),
        "Z": facts("Z", title="z title", project_id=None, backup="covered", offload_state="offloaded", offloaded_at=DAYS_AGO(5), offloaded_bytes=10, last_active_epoch=DAYS_AGO(70)),
        "a": facts("a", offload_state="offloaded", offloaded_at=DAYS_AGO(1), offloaded_bytes=5)})
    answer = run([rec("a")], save, raw={"X": {"origin": "imported"}})
    rows = by_uuid(answer)
    assert [(p.project_id, p.name, sorted(r.session_uuid for r in p.sessions)) for p in answer.projects] == [(1, "alpha", ["Y", "a"]), (2, "empty one", ["X"]), (None, None, ["Z"])]
    x = rows["X"]
    assert (x.state, x.title, x.backup, x.offloaded_bytes, x.creator) == ("offloaded", "x title", "covered", 900, "imported")
    assert x.created_at.startswith("2026-10-04") and x.idle_days == pytest.approx(50.0) and x.hold_until.startswith("2026-12-07") and x.offloaded_at.startswith("2026-11-30")
    assert rows["Z"].created_at is None and rows["Z"].idle_days == pytest.approx(70.0)
    assert answer.summary.sessions == 4 and answer.summary.offloaded == 4 and len(rows) == 4


def test_a_project_name_the_table_lacks_comes_from_the_rows_and_a_stale_id_is_no_project() -> None:
    answer = run([rec("a", project=7, name="seven")], projects={}, raw={})
    assert {p.project_id: p.name for p in answer.projects} == {7: "seven"}
    save = SaveSessionData({"Q": facts("Q", offload_state="offloaded", project_id=55)})
    assert [(p.project_id, [r.session_uuid for r in p.sessions]) for p in run([], save, projects={1: "alpha"}).projects] == [(1, []), (None, ["Q"])]


def test_an_offloaded_record_stays_offloaded_and_a_ledger_state_outranks_the_row() -> None:
    save = SaveSessionData({"S": facts("S", offload_state="offloaded", offloaded_at=DAYS_AGO(1))})
    rows = by_uuid(run([rec("S", asleep=True), rec("M", asleep=True, offloaded=True)], save))
    assert rows["S"].state == "offloaded" and rows["M"].state == "offloaded"


def test_backup_comes_from_the_port() -> None:
    save = SaveSessionData({"a": facts("a", backup="covered", bytes_on_disk=10, conversations=(("ca", 10, False),)), "b": facts("b", backup="behind", bytes_on_disk=20, conversations=(("cb", 20, False),)),
                            "c": facts("c", backup="none", bytes_on_disk=30, conversations=(("cc", 30, False),))}, vault_bytes=99)
    answer = run([rec("a"), rec("b"), rec("c")], save)
    assert [by_uuid(answer)[u].backup for u in "abc"] == ["covered", "behind", "none"]
    assert (answer.summary.disk_bytes, answer.summary.vault_bytes, answer.summary.backup_behind) == (60, 99, 2)


def test_creator_follows_the_agent_made_records_then_swarm_automation_and_the_rows_origin() -> None:
    records = [rec("ag", origin="created"), rec("sw", origin="created", swarm=3), rec("au", origin="created"), rec("ow", origin="created"), rec("ad", origin="adopted"), rec("im", origin="imported"), rec("ob", origin="observed")]
    rows = by_uuid(run(records, agents=frozenset({"ag"}), raw={"au": {"kind": "automated"}}))
    assert {u: rows[u].creator for u in rows} == {"ag": "agent", "sw": "swarm", "au": "automation", "ow": "owner", "ad": "adopted", "im": "imported", "ob": "observed"}
    unreadable = by_uuid(run([rec("ow", origin="created")], agents=None))["ow"]
    assert unreadable.creator == "owner"
    assert by_uuid(run([rec("x", origin="")], agents=None))["x"].creator is None


def test_history_rows_are_not_sessions_and_bytes_count_once_per_conversation() -> None:
    save = SaveSessionData({
        "T": facts("T", bytes_on_disk=300, backup="covered", conversations=(("c2", 200, False), ("c1", 100, False), ("hub", 1000, False))),
        "U": facts("U", bytes_on_disk=1050, backup="covered", conversations=(("u1", 50, False), ("hub", 1000, False))),
        "S": facts("S", offload_state="offloaded", history_of="T", offloaded_bytes=100, conversations=(("c1", 100, True),)),
        "H": facts("H", offload_state="offloaded", history_of="T", project_id=1, offloaded_bytes=7, conversations=(("c0", 7, True),))}, vault_bytes=1)
    answer = run([rec("T"), rec("U"), rec("S", asleep=True)], save)
    assert sorted(by_uuid(answer)) == ["T", "U"] and answer.summary.sessions == 2
    assert answer.summary.disk_bytes == 200 + 100 + 1000 + 50 and answer.summary.offloaded_bytes == 0
    both = run([rec("T"), rec("U")], SaveSessionData({"T": facts("T", conversations=(("hub", 1000, True),)), "U": facts("U", conversations=(("hub", 1000, True),))}))
    assert both.summary.offloaded_bytes == 1000


def test_every_save_column_is_null_not_zero_while_the_save_plugin_is_off() -> None:
    answer = run([rec("a"), rec("b", asleep=True)], None, reason="save_off")
    row = by_uuid(answer)["a"]
    assert (row.bytes_on_disk, row.backup, row.offload_state, row.offloaded_at, row.hold_until, row.offloaded_bytes) == (None,) * 6
    s = answer.summary
    assert (s.disk_bytes, s.vault_bytes, s.backup_behind) == (None, None, None) and s.sessions == 2
    assert answer.save_available is False and answer.save_reason == "save_off"


def test_projects_group_the_rows_with_empty_ones_and_the_no_project_group_last() -> None:
    answer = run([rec("a"), rec("b"), rec("n", project=None, name=None), rec("r", host="peer-1")])
    assert [(p.project_id, len(p.sessions)) for p in answer.projects] == [(1, 2), (2, 0), (None, 1)]
    assert answer.summary.projects == 2 and answer.summary.sessions == 3


def test_creators_and_project_names_are_read_from_the_database(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = tmp_path / "state"
    state.mkdir()
    conn = migrated_connection(state)
    conn.execute("INSERT INTO session_creators (session_uuid, creator_uuid, created_at) VALUES ('mcp-made', 'p', 'now')")
    conn.execute("INSERT INTO agent_spawn_links (child_id, child_uuid, parent_id, parent_kind, spawned_at) VALUES ('c1', 'spawned', 'p1', 'session', 1.0)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: state)
    agents, _names = sources.read_db()
    assert agents == frozenset({"mcp-made", "spawned"})


class FakePort:

    def __init__(self, reading: SaveSessionData) -> None:
        self.reading = reading

    def read(self) -> SaveSessionData:
        return self.reading


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    migrated_connection(state).close()
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: state)
    records: List[SessionRecord] = [rec("L", lifecycle="running"), rec("A", asleep=True), rec("G", closed=True)]

    async def fake_records(app_state, **kw):
        assert kw.get("include_automated") is True
        return records

    monkeypatch.setattr(session_records_routes, "stored_record_rows", fake_records)
    monkeypatch.setattr(service, "_raw_rows", lambda: {})
    app.dependency_overrides[require_auth] = lambda: None
    service.reset_cache()
    yield TestClient(app)
    app.dependency_overrides.pop(require_auth, None)
    ports.unregister(session_data.PORT)
    service.reset_cache()


def test_the_route_answers_the_documented_shape_with_the_plugin_on(client) -> None:
    ports.register(session_data.PORT, FakePort(SaveSessionData({"A": facts("A", backup="behind", bytes_on_disk=5), "O": facts("O", title="off", project="alpha", backup="covered", offload_state="offloaded",
                                                                                                    offloaded_at=DAYS_AGO(2), hold_until=DAYS_AGO(-5), offloaded_bytes=7)}, vault_bytes=11)))
    body = client.get("/api/v1/sessions/data", params={"fresh": "true"}).json()
    assert body["save_available"] is True and set(body["summary"]) == {"sessions", "projects", "live", "asleep", "closed", "offloaded", "disk_bytes", "offloaded_bytes", "vault_bytes", "backup_behind"}
    rows = {r["session_uuid"]: r for p in body["projects"] for r in p["sessions"]}
    assert set(rows) == {"L", "A", "G", "O"} and rows["O"]["state"] == "offloaded" and rows["A"]["backup"] == "behind"
    assert set(rows["A"]) >= {"state", "created_at", "last_active_at", "idle_days", "bytes_on_disk", "backup", "offload_state", "offloaded_at", "hold_until", "creator"}
    assert body["summary"]["live"] == 1 and body["summary"]["offloaded"] == 1 and body["summary"]["vault_bytes"] == 11


def test_the_route_with_the_plugin_off_answers_null_columns(client) -> None:
    body = client.get("/api/v1/sessions/data", params={"fresh": "true"}).json()
    assert body["save_available"] is False and body["save_reason"] == "save_off"
    row = next(r for p in body["projects"] for r in p["sessions"] if r["session_uuid"] == "A")
    assert row["bytes_on_disk"] is None and row["backup"] is None and body["summary"]["disk_bytes"] is None


def test_a_port_that_reports_unavailable_is_null_columns_with_the_reason(client) -> None:
    ports.register(session_data.PORT, FakePort(SaveSessionData(unavailable="vault_unavailable")))
    body = client.get("/api/v1/sessions/data", params={"fresh": "true"}).json()
    assert body["save_available"] is False and body["save_reason"] == "vault_unavailable"
    assert all(r["backup"] is None for p in body["projects"] for r in p["sessions"])


def test_the_answer_is_kept_briefly_and_fresh_skips_it(client) -> None:
    reads: List[int] = []
    ports.register(session_data.PORT, SimpleNamespace(read=lambda: reads.append(1) or SaveSessionData()))
    client.get("/api/v1/sessions/data")
    client.get("/api/v1/sessions/data")
    assert len(reads) == 1
    client.get("/api/v1/sessions/data", params={"fresh": "true"})
    assert len(reads) == 2


def test_the_route_needs_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    app.dependency_overrides.pop(require_auth, None)
    assert TestClient(app).get("/api/v1/sessions/data").status_code in (401, 403)


def test_the_mcp_tool_is_a_read_tool_and_passes_fresh_explicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "session_data_get" in tools._TOOLS and "session_data_get" not in tools.WRITE_TOOLS
    seen: List[Dict[str, Any]] = []

    async def fake(request, **kw):
        seen.append(kw)
        return {"generated_at": "x", "save_available": False, "save_reason": None, "summary": {}, "projects": []}

    monkeypatch.setattr(sessions_data_routes, "get_sessions_data", fake)
    view = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    out = asyncio.run(tools.call_tool(view, AgentCaller("ses_a", "cloude_a", "ses_a"), "session_data_get", {"fresh": True}))
    assert not out.get("isError") and seen == [{"fresh": True}]
    assert not asyncio.run(tools.call_tool(view, AgentCaller("ses_a", "cloude_a", "ses_a"), "session_data_get", {})).get("isError")
    assert seen[-1] == {"fresh": False}
