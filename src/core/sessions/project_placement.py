
import os
import sqlite3
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

import structlog

from src.core.dev_tools.git_guard import git_available
from src.core.sessions.project_creator import ProjectCreator, caller_project
from src.core.tmux_listing import TmuxListing
from src.core.transcript_import_paths import canonical, git_top_level

logger = structlog.get_logger()
GIT_PROBE_TIMEOUT_SECONDS = 2


def _git_read(folder: str, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    try:
        result = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C", folder, *args],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=GIT_PROBE_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("session_worktree_git_probe_failed", folder=folder, error_type=type(exc).__name__)
        return b""
    if result.returncode:
        logger.warning("session_worktree_git_probe_failed", folder=folder, returncode=result.returncode)
        return b""
    return result.stdout


def main_worktree(folder: str) -> str | None:
    top = git_top_level(folder)
    if top is None or not Path(top, ".git").is_file() or not git_available():
        return None
    dirs = _git_read(folder, "rev-parse", "--path-format=absolute", "--absolute-git-dir", "--git-common-dir")
    private_dir, separator, common_dir = dirs.removesuffix(b"\n").partition(b"\n")
    if not separator or private_dir == common_dir:
        return None
    main, _, _ = _git_read(folder, "worktree", "list", "--porcelain", "-z").partition(b"\0")
    if not main.startswith(b"worktree "):
        return None
    root = canonical(os.fsdecode(main.removeprefix(b"worktree ")))
    return root if root != canonical(top) else None


def company_in_folder(conn: sqlite3.Connection, folder: str) -> int | None:
    target = Path(canonical(folder) or folder)
    best_id = None
    best_depth = -1
    for company_id, raw in conn.execute("SELECT id, folder FROM companies WHERE folder IS NOT NULL ORDER BY id"):
        normalized = canonical(os.path.expanduser(raw))
        if not normalized:
            continue
        candidate = Path(normalized)
        depth = len(candidate.parts)
        if depth > best_depth and target.is_relative_to(candidate):
            best_id = int(company_id)
            best_depth = depth
    return best_id


def measure_launch_folder(
    listing: TmuxListing, name: str, working_dir: str | None, probe: Callable[[str], str | None],
) -> tuple[str | None, str | None]:
    from src.core.session_adopt_persist import find_live_instance

    live = find_live_instance(listing, name) if listing.ok else None
    if live is None:
        return working_dir, None
    cwd = working_dir or live.get("working_dir") or probe(name)
    return cwd, main_worktree(canonical(cwd) or cwd) if cwd else None


def company_and_creator(
    conn: sqlite3.Connection, folder: str, creator: ProjectCreator | None,
) -> tuple[int | None, str | None]:
    company_id = company_in_folder(conn, folder)
    if company_id is not None or creator is None:
        return company_id, None
    parent = caller_project(conn, creator)
    return (parent[1], parent[2]) if parent is not None else (None, None)


def main_project_placement(main: str, cwd: str, roots: Mapping[str, int]) -> tuple[str, int | None] | None:
    checkout = git_top_level(cwd)
    if checkout is None:
        return None
    projects = {canonical(root) or root: pid for root, pid in roots.items() if root.startswith("/")}
    directory = Path(cwd)
    checkout_root = Path(checkout)
    if any(Path(root).is_relative_to(checkout_root) and directory.is_relative_to(root) for root in projects):
        return None
    return main, projects.get(main)


def keep_checkout_project(
    conn: sqlite3.Connection, cwd: str | None, stored_cwd: str | None,
    stored_project: int | None, matched_project: int | None,
) -> bool:
    if stored_project is None or matched_project is None or stored_project == matched_project:
        return False
    observed, previous = canonical(cwd), canonical(stored_cwd)
    if observed is None or previous is None:
        return False
    checkout = git_top_level(observed)
    if checkout is None or not Path(previous).is_relative_to(checkout) or not Path(checkout, ".git").is_file():
        return False
    rows = dict(conn.execute(
        "SELECT id, root FROM projects WHERE id IN (?, ?) AND archived_at IS NULL",
        (stored_project, matched_project),
    ).fetchall())
    ancestor = canonical(rows.get(matched_project))
    return stored_project in rows and ancestor is not None and Path(ancestor) in Path(checkout).parents
