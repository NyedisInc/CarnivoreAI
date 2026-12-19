
import sqlite3
from pathlib import Path

import pytest

from src.core.project_writes import create_project
from src.core.session_adopt_persist import persist_adoption
from src.core.session_project_binding import resolve_project_binding
from src.core.sessions import project_placement
from tests.python.projects.test_session_project_placement import (  # noqa: F401
    _allow_tmp_project_roots,
    _git,
    _launch,
    _listing,
    checkout,
    conn,
)


def test_readopt_keeps_main_project(  # noqa: F811
    conn: sqlite3.Connection, checkout: tuple[int, int, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent, ancestor, linked = checkout
    assert _launch(conn, linked, monkeypatch)["project_id"] == parent

    def refuse_git(*args: object) -> bytes:
        pytest.fail("adoption invoked Git")

    monkeypatch.setattr(project_placement, "_git_read", refuse_git)
    persist_adoption(conn, socket="carnivore-test-placement", name="carnivore_test", listing=_listing(linked), correlate=False)
    row = conn.execute("SELECT project_id FROM sessions WHERE tmux_name = 'carnivore_test'").fetchone()
    assert row[0] == parent, f"re-adopt moved the session from main {parent} to {row[0]} (ancestor {ancestor})"


def test_first_linked_checkout_registers_main_root(  # noqa: F811
    conn: sqlite3.Connection, checkout: tuple[int, int, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent, ancestor, linked = checkout
    main = conn.execute("SELECT root FROM projects WHERE id = ?", (parent,)).fetchone()[0]
    conn.execute("DELETE FROM projects WHERE id = ?", (parent,))
    project_id = _launch(conn, linked, monkeypatch)["project_id"]
    assert project_id != ancestor
    project = conn.execute("SELECT root, display_name FROM projects WHERE id = ?", (project_id,)).fetchone()
    assert tuple(project) == (main, Path(main).name)
    second = linked.parent / "another checkout"
    _git(Path(main), "worktree", "add", "--detach", str(second))
    bound = resolve_project_binding(conn, str(second), allow_create=True, session_folder=True,
                                    main_worktree_root=project_placement.main_worktree(str(second)))
    assert bound.project_id == project_id
    assert not bound.created_project


def test_readopt_can_use_project_registered_at_checkout(  # noqa: F811
    conn: sqlite3.Connection, checkout: tuple[int, int, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent, _, linked = checkout
    assert _launch(conn, linked, monkeypatch)["project_id"] == parent
    registered = create_project(conn, name="Checkout project", path=str(linked))
    persist_adoption(conn, socket="carnivore-test-placement", name="carnivore_test", listing=_listing(linked), correlate=False)
    row = conn.execute("SELECT project_id FROM sessions WHERE tmux_name = 'carnivore_test'").fetchone()
    assert row[0] == registered["id"]
