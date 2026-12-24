
from __future__ import annotations

import os
import tempfile
from types import SimpleNamespace

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_st_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_st_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

from src.core.sessions.same_title import StoppedMatch, match_stopped_rows  # noqa: E402


def _row(uuid, title, working_dir, **extra):
    base = {
        "session_uuid": uuid,
        "title": title,
        "working_dir": working_dir,
        "tmux_session": f"carnivore_{uuid}",
        "agent_type": "claude",
        "lifecycle": "stopped",
        "archived_at": None,
        "lifecycle_checked_at": "2026-12-18T19:47:46Z",
    }
    base.update(extra)
    return base


def test_matches_same_folder_and_same_title(tmp_path):
    rows = [_row("u1", "Fleet Docker", str(tmp_path))]
    found = match_stopped_rows(rows, str(tmp_path), "Fleet Docker")
    assert found == [
        StoppedMatch(
            session_uuid="u1",
            title="Fleet Docker",
            tmux_session="carnivore_u1",
            agent_type="claude",
            last_seen="2026-12-18T19:47:46Z",
            asleep=False,
        )
    ]


def test_title_compares_trimmed_and_case_folded(tmp_path):
    rows = [_row("u1", "Fleet Docker", str(tmp_path))]
    assert len(match_stopped_rows(rows, str(tmp_path), "  fleet docker ")) == 1


def test_other_title_other_folder_and_archived_rows_do_not_match(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    rows = [
        _row("u1", "Something else", str(tmp_path)),
        _row("u2", "Fleet Docker", str(other)),
        _row("u3", "Fleet Docker", str(tmp_path), archived_at="2026-12-19T00:00:00Z"),
        _row("u4", "Fleet Docker", str(tmp_path), lifecycle="running"),
    ]
    assert match_stopped_rows(rows, str(tmp_path), "Fleet Docker") == []


def test_folder_spelling_is_canonicalised(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    rows = [_row("u1", "Signal Fire", str(real))]
    assert len(match_stopped_rows(rows, str(link), "Signal Fire")) == 1


def test_blank_title_never_matches(tmp_path):
    rows = [_row("u1", "", str(tmp_path)), _row("u2", None, str(tmp_path))]
    assert match_stopped_rows(rows, str(tmp_path), "  ") == []


def test_asleep_row_matches_and_is_flagged(tmp_path):
    rows = [
        _row("u1", "Fantasy Hockey 2026", str(tmp_path), lifecycle_source="slept_by_user"),
        _row("u2", "Fantasy Hockey 2026", str(tmp_path)),
    ]
    found = match_stopped_rows(rows, str(tmp_path), "Fantasy Hockey 2026")
    assert {m.session_uuid: m.asleep for m in found} == {"u1": True, "u2": False}


def test_stopped_same_title_includes_asleep_but_not_peer_shadow(tmp_path, monkeypatch):
    from src.core.sessions import same_title

    folder = str(tmp_path)
    rows = [
        _row("a", "Fantasy Hockey 2026", folder, id=3, lifecycle_source="slept_by_user", lifecycle_checked_at="2026-12-18T10:00:00Z"),
        _row("b", "Fantasy Hockey 2026", folder, id=2, lifecycle_checked_at="2026-12-18T12:00:00Z"),
        _row("c", "Fantasy Hockey 2026", folder, id=1, origin="peer", lifecycle_checked_at="2026-12-18T13:00:00Z"),
    ]
    monkeypatch.setattr(same_title, "cached_rows", lambda db, archived, automated: rows)
    found = same_title.stopped_same_title(tmp_path / "x.db", folder, "Fantasy Hockey 2026")
    assert [m.session_uuid for m in found] == ["b", "a"]
    assert [m.asleep for m in found] == [False, True]


def _client(monkeypatch, matches):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api import session_same_title_routes as mod
    from src.api.auth import require_auth

    monkeypatch.setattr(mod, "stopped_same_title", lambda db, wd, title: matches)
    monkeypatch.setattr(type(mod.settings), "get_state_dir", lambda self: os.path.dirname(__file__))
    monkeypatch.setattr(mod, "_db_exists", lambda path: True)
    app = FastAPI()
    app.include_router(mod.router, prefix="/api/v1")
    app.state.services = SimpleNamespace(probe_health=SimpleNamespace(health=SimpleNamespace(ok=True)))
    app.dependency_overrides[require_auth] = lambda: True
    return TestClient(app)


def test_route_returns_matches(monkeypatch):
    match = StoppedMatch("u1", "Fleet Docker", "carnivore_docker", "claude", "2026-12-18T19:47:46Z", False)
    client = _client(monkeypatch, [match])
    body = client.get("/api/v1/sessions/same-title", params={"working_dir": "/x", "title": "Fleet Docker"}).json()
    assert body["matches"][0]["session_uuid"] == "u1"
    assert body["matches"][0]["last_seen"] == "2026-12-18T19:47:46Z"
    assert body["matches"][0]["asleep"] is False


def test_route_carries_asleep_flag(monkeypatch):
    client = _client(monkeypatch, [StoppedMatch("u1", "t", "n", "claude", None, True)])
    body = client.get("/api/v1/sessions/same-title", params={"working_dir": "/x", "title": "t"}).json()
    assert body["matches"][0]["asleep"] is True


def test_route_answers_empty_while_probe_unhealthy(monkeypatch):
    from src.api import session_same_title_routes as mod

    client = _client(monkeypatch, [StoppedMatch("u1", "t", "n", "claude", None, False)])
    client.app.state.services = SimpleNamespace(probe_health=SimpleNamespace(health=SimpleNamespace(ok=False)))
    body = client.get("/api/v1/sessions/same-title", params={"working_dir": "/x", "title": "t"}).json()
    assert body == {"matches": []}
    assert mod.router.routes


def test_route_requires_auth():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api import session_same_title_routes as mod

    app = FastAPI()
    app.include_router(mod.router, prefix="/api/v1")
    resp = TestClient(app).get("/api/v1/sessions/same-title", params={"working_dir": "/x", "title": "t"})
    assert resp.status_code in (401, 403)
