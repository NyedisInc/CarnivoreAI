
import asyncio
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from structlog.testing import capture_logs

from src.api import session_crud_routes
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.project_lineage.creator_parents import read_creator_parents
from src.core.project_lineage.parents import parent_project_ids
from src.core.mcp.caller import AgentCaller
from src.core.mcp.session_creators import project_context
from src.core.project_writes import create_project
from src.core.session_adopt_persist import persist_adoption
from src.core.session_manager import SessionManager
from src.core.session_project_binding import resolve_project_binding
from src.core.sessions.project_creator import ProjectCreator, project_creator
from src.core.sessions import project_placement
from src.core.tmux_listing import TmuxListing
from src.core import transcript_import_paths
from src.models import CreateSessionRequest, Session


@pytest.fixture(autouse=True)
def _allow_tmp_project_roots(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcript_import_paths, "SCRATCH_PREFIXES", ("/nonexistent-scratch-root",))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    state = tmp_path / "state"
    state.mkdir()
    result = ensure_db_migrated(state, 4, "0.0.0")
    assert result.status == "ok", result.message
    with closing(connect(db_path_for(state))) as connection:
        yield connection


def _company(conn: sqlite3.Connection, name: str, folder: Path) -> int:
    row = conn.execute(
        "INSERT INTO companies(name, folder, created_at, updated_at) VALUES (?, ?, 'now', 'now') RETURNING id",
        (name, str(folder)),
    ).fetchone()
    return int(row[0])


def _git(folder: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(folder), *args], check=True, capture_output=True,
    )


def _listing(folder: Path) -> TmuxListing:
    return TmuxListing.answered([{"name": "carnivore_test", "created_at_epoch": 10, "working_dir": str(folder)}])


def _launch(conn: sqlite3.Connection, folder: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Row:
    db_file = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    manager = object.__new__(SessionManager)
    monkeypatch.setattr(manager, "_writable_datastore_connection", lambda: connect(db_file))
    monkeypatch.setattr(manager, "_probe_instances", lambda: ("carnivore-test-placement", _listing(folder)))
    result = manager.persist_creation("carnivore_test", working_dir=str(folder))
    assert result.recorded, result.detail
    return conn.execute("SELECT project_id, project_attribution FROM sessions WHERE tmux_name = 'carnivore_test'").fetchone()


@pytest.fixture
def checkout(conn: sqlite3.Connection, tmp_path: Path) -> tuple[int, int, Path]:
    repo = tmp_path / "main"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "initial")
    parent = create_project(conn, name="Main", path=str(repo))["id"]
    other = tmp_path / "Other Company"
    other.mkdir()
    _company(conn, "Other", other)
    ancestor = create_project(conn, name="Other", path=str(other))["id"]
    linked = other / "unrelated name"
    _git(repo, "worktree", "add", "--detach", str(linked))
    return parent, ancestor, linked


def test_linked_worktree_uses_main_project(
    conn: sqlite3.Connection, checkout: tuple[int, int, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent, _, linked = checkout
    bound = _launch(conn, linked, monkeypatch)
    assert bound["project_id"] == parent
    assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 2


def test_adopt_unregistered_checkout_keeps_original_attribution_without_git(
    conn: sqlite3.Connection, checkout: tuple[int, int, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, ancestor, linked = checkout

    def fail_if_called(*args: object) -> bytes:
        pytest.fail("adoption ran Git")

    conn.execute("DELETE FROM projects WHERE id = ?", (ancestor,))
    monkeypatch.setattr(project_placement, "_git_read", fail_if_called)
    result = persist_adoption(conn, socket="carnivore-test-placement", name="carnivore_test",
                              listing=_listing(linked), correlate=False)
    assert result.persisted
    row = conn.execute("SELECT project_id, project_attribution FROM sessions").fetchone()
    assert tuple(row) == (None, "none")
    assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 1


@pytest.mark.parametrize("timeout", [False, True])
def test_git_error_falls_back_outside_write_transaction(
    conn: sqlite3.Connection, checkout: tuple[int, int, Path], monkeypatch: pytest.MonkeyPatch, timeout: bool,
) -> None:
    _, ancestor, linked = checkout
    conn.execute("DELETE FROM projects WHERE id = ?", (ancestor,))
    db_file = Path(conn.execute("PRAGMA database_list").fetchone()[2])

    def failed_git(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        with closing(connect(db_file)) as probe:
            probe.execute("PRAGMA busy_timeout = 0")
            probe.execute("BEGIN IMMEDIATE")
            probe.execute("ROLLBACK")
        if timeout:
            raise subprocess.TimeoutExpired("git", project_placement.GIT_PROBE_TIMEOUT_SECONDS)
        return subprocess.CompletedProcess([], 128, b"", b"")

    monkeypatch.setattr(project_placement.subprocess, "run", failed_git)
    with capture_logs() as events:
        bound = _launch(conn, linked, monkeypatch)
    row = conn.execute("SELECT root, company_id FROM projects WHERE id = ?", (bound["project_id"],)).fetchone()
    assert row["root"] == str(linked) and row["company_id"] is not None
    assert any(event["log_level"] == "warning" and event["event"].startswith("session_worktree_git") for event in events)


def test_company_folder_assigns_company(conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    org = tmp_path / "Org"
    company_folder = org / "Tooling"
    handoff = company_folder / "handoff"
    handoff.mkdir(parents=True)
    alias = tmp_path / "development-link"
    alias.symlink_to(org, target_is_directory=True)
    _company(conn, "Outer", org)
    company_id = _company(conn, "Tooling", alias / "Tooling")
    result = _launch(conn, handoff, monkeypatch)
    row = conn.execute("SELECT company_id FROM projects WHERE id = ?", (result["project_id"],)).fetchone()
    assert row[0] == company_id


def test_agent_launch_inherits_company_and_parent(conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "fleet"
    repo.mkdir()
    company_id = _company(conn, "Tooling", repo)
    parent = resolve_project_binding(conn, str(repo), allow_create=True)
    conn.execute("UPDATE projects SET company_id = ? WHERE id = ?", (company_id, parent.project_id))
    creator = conn.execute(
        "INSERT INTO sessions (session_uuid, project_id, origin, created_at, updated_at) "
        "VALUES ('creator-uuid', ?, 'created', 'now', 'now') RETURNING session_uuid",
        (parent.project_id,),
    ).fetchone()
    scratch = tmp_path / "scratch-dir"
    scratch.mkdir()
    token = project_creator.set(ProjectCreator(session_uuid=creator[0]))
    try:
        child = _launch(conn, scratch, monkeypatch)
    finally:
        project_creator.reset(token)
    row = conn.execute("SELECT company_id FROM projects WHERE id = ?", (child["project_id"],)).fetchone()
    assert row[0] == company_id
    rows = [dict(row) for row in conn.execute("SELECT id, uid, root, host_key, archived_at FROM projects")]
    assert parent_project_ids(rows, creator_parents=read_creator_parents(conn))[child["project_id"]] == parent.project_id


def test_unresolved_token_caller_mints_a_project(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    caller = AgentCaller("mcp-token:test", "mcp-token:test", "mcp-token:test")

    async def launch() -> sqlite3.Row:
        async with project_context(None, caller):
            return _launch(conn, tmp_path, monkeypatch)

    bound = asyncio.run(launch())
    assert bound["project_attribution"] == "derived_deepest"
    assert conn.execute("SELECT company_id FROM projects WHERE id = ?", (bound["project_id"],)).fetchone()[0] is None


@pytest.mark.parametrize("creator_id", [0, None])
def test_pre_registered_session_folder_gets_its_own_project(
    conn: sqlite3.Connection, tmp_path: Path, creator_id: int | None,
) -> None:
    parent_dir = tmp_path / "parent"
    child_dir = tmp_path / "child"
    parent_dir.mkdir()
    child_dir.mkdir()
    parent = create_project(conn, name="Parent", path=str(parent_dir))
    child = create_project(conn, name="Child", path=str(child_dir), session_folder=True,
                           creator_project_id=parent["id"] if creator_id is None else creator_id)
    assert child["id"] != parent["id"]
    assert child["root"] == str(child_dir)
    assert child["company_id"] is None
    if creator_id is None:
        assert read_creator_parents(conn)[child["uid"]] == parent["uid"]


def test_paired_create_with_unmapped_creator_mints_a_project(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def create(request: object, body: CreateSessionRequest) -> Session:
        bound = _launch(conn, Path(body.working_dir), monkeypatch)
        assert bound["project_attribution"] == "derived_deepest"
        return Session(id="ses_test", working_dir=body.working_dir)

    monkeypatch.setattr(session_crud_routes, "create_session_with_extra", create)
    request = SimpleNamespace(state=SimpleNamespace(peer_grant=object()))
    body = CreateSessionRequest(working_dir=str(tmp_path), peer_creator_project_uid="f" * 32)
    assert asyncio.run(session_crud_routes.create_session(request, body)).id == "ses_test"
    assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 1


def test_companyless_creator_supplies_parent_but_keeps_distinct_folder(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent_dir = tmp_path / "parent"
    child_dir = tmp_path / "child"
    parent_dir.mkdir()
    child_dir.mkdir()
    parent = create_project(conn, name="Parent", path=str(parent_dir))
    token = project_creator.set(ProjectCreator(project_id=parent["id"]))
    try:
        with capture_logs() as events:
            bound = _launch(conn, child_dir, monkeypatch)
    finally:
        project_creator.reset(token)
    child = conn.execute("SELECT uid, root, company_id FROM projects WHERE id = ?", (bound["project_id"],)).fetchone()
    assert child["root"] == str(child_dir)
    assert child["company_id"] is None
    assert read_creator_parents(conn)[child["uid"]] == parent["uid"]
    assert any(event["event"] == "session_project_minted_without_company" and event["log_level"] == "warning" for event in events)


def test_session_move_keeps_original_folder_binding(
    conn: sqlite3.Connection, checkout: tuple[int, int, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.core.session_move.record import write_moved_row

    parent, ancestor, linked = checkout
    conn.execute("DELETE FROM projects WHERE id = ?", (ancestor,))
    row_id = conn.execute(
        "INSERT INTO sessions (session_uuid, project_id, origin, created_at, updated_at) "
        "VALUES ('moving-uuid', ?, 'created', 'now', 'now') RETURNING id",
        (parent,),
    ).fetchone()[0]

    def fail_if_called(*args: object) -> bytes:
        pytest.fail("session move ran Git")

    monkeypatch.setattr(project_placement, "_git_read", fail_if_called)
    moved = write_moved_row(conn, row_id=row_id, destination=str(linked), stored_project_id=parent,
                            claude_session_uuid=None, now="now")
    assert moved.project_created
    assert moved.project_id != parent
    row = conn.execute("SELECT root, company_id FROM projects WHERE id = ?", (moved.project_id,)).fetchone()
    assert tuple(row) == (str(linked), None)
