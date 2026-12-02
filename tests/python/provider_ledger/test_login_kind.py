
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from src.core.db import connect
from src.core.provider_ledger import login_kind
from src.core.session_store import list_sessions
from tests.layouts_helpers import migrated
from tests.test_provider_login_route import ACCOUNTS_URL, MANAGED_CLAUDE, add, client  # noqa: F401


def _row(conn: sqlite3.Connection, uuid: str, app_id: str, kind: str | None = None) -> None:
    conn.execute(
        "INSERT INTO sessions (session_uuid, tmux_socket, tmux_name, tmux_created_epoch, origin, lifecycle, "
        "legacy_session_id, kind, created_at, updated_at) VALUES (?, 'carnivore', ?, 1790000400, 'created', "
        "'stopped', ?, ?, 'n', 'n')", (uuid, f"carnivore_{uuid}", app_id, kind))
    conn.commit()


def test_a_stamped_login_row_is_left_out_of_the_listing_and_back_with_include_automated(tmp_path: Path) -> None:
    with closing(connect(migrated(tmp_path / "state"), create=False)) as conn:
        _row(conn, "login1", "ses_login001")
        _row(conn, "work1", "ses_work0001")
        assert login_kind.mark_login_session(conn, "ses_login001") is True
        names = {r["session_uuid"] for r in list_sessions(conn, include_automated=False)}
        everything = {r["session_uuid"] for r in list_sessions(conn, include_automated=True)}
    assert names == {"work1"}
    assert everything == {"login1", "work1"}


def test_the_stamp_touches_only_its_own_unclassified_row(tmp_path: Path) -> None:
    with closing(connect(migrated(tmp_path / "state"), create=False)) as conn:
        _row(conn, "a", "ses_aaaaaaaa", kind="interactive")
        _row(conn, "b", "ses_bbbbbbbb")
        assert login_kind.mark_login_session(conn, "ses_aaaaaaaa") is False
        assert login_kind.mark_login_session(conn, "not-an-app-id") is False
        assert login_kind.mark_login_session(conn, "ses_missing0") is False
        kinds = dict(conn.execute("SELECT session_uuid, kind FROM sessions").fetchall())
    assert kinds == {"a": "interactive", "b": None}


def test_the_login_route_stamps_the_session_it_created(client, monkeypatch) -> None:  # noqa: F811
    seen: list = []
    monkeypatch.setattr(login_kind, "stamp_login_session", lambda manager, sid: seen.append(sid) or True)
    add(client, "claude1", MANAGED_CLAUDE)
    answer = client.post(f"{ACCOUNTS_URL}/claude1/login")
    assert answer.status_code == 200
    assert seen == [answer.json()["session_id"]]
