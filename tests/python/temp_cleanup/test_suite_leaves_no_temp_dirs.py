
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.helpers import temp_dir_cleanup

REPO_ROOT = Path(__file__).resolve().parents[3]
CLEAN_CHILD = "tests/python/timeline/test_census.py"
KILLED_CHILD = "tests/python/temp_cleanup/child_killed_run.py"
SESSION_FOLDER = re.compile(r"^ccp\d+$")


def _run_child(tmp_path: Path, module: str) -> tuple[int, Path]:
    child_tmp = tmp_path / "child-tmp"
    child_tmp.mkdir(exist_ok=True)
    env = {**os.environ, "TMPDIR": str(child_tmp)}
    for name in ("CARNIVORE_STATE_DIR", "CLOUDE_STATE_DIR", "CLOUDECODE_STATE_DIR", "LOG_DIRECTORY", "DEFAULT_WORKING_DIR",
                 "CLOUDE_CLAUDE_SETTINGS_PATH", "CLOUDE_CODEX_DIR", "CLOUDE_SHARED_MCP_PATH"):
        env.pop(name, None)
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-n0", "-p", "no:cacheprovider", "--basetemp", str(tmp_path / "base"), module],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=600, check=False,
    )
    return done.returncode, child_tmp


def _names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_a_clean_run_removes_every_temp_dir_it_made(tmp_path: Path) -> None:
    code, child_tmp = _run_child(tmp_path, CLEAN_CHILD)
    assert code == 0
    assert _names(child_tmp) == []


def test_a_killed_run_leaves_only_its_one_session_folder(tmp_path: Path) -> None:
    code, child_tmp = _run_child(tmp_path, KILLED_CHILD)
    assert code != 0, "the child must have been killed"
    left = _names(child_tmp)
    assert len(left) == 1 and SESSION_FOLDER.match(left[0]), left
    assert len(_names(child_tmp / left[0])) >= 3


def test_the_next_run_removes_a_killed_runs_folder(tmp_path: Path) -> None:
    _run_child(tmp_path, KILLED_CHILD)
    code, child_tmp = _run_child(tmp_path, CLEAN_CHILD)
    assert code == 0
    assert _names(child_tmp) == []


def test_prune_stale_keeps_a_live_pids_folder(tmp_path: Path) -> None:
    (tmp_path / f"ccp{os.getpid()}").mkdir()
    (tmp_path / "ccp999999999").mkdir()
    (tmp_path / "other").mkdir()
    assert temp_dir_cleanup.prune_stale(tmp_path) == 1
    assert _names(tmp_path) == [f"ccp{os.getpid()}", "other"]


def test_darwin_user_temp_uses_short_tmp_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempfile, "gettempdir", lambda: "/var/folders/cz/l7vtxb4d71s6qxc4zsycd8400000gp/T")
    monkeypatch.setattr(temp_dir_cleanup, "prune_stale", lambda _root: 0)
    assert temp_dir_cleanup._choose_base_root() == Path("/tmp")

    custom = tmp_path / "custom-tmp"
    custom.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(custom))
    assert temp_dir_cleanup._choose_base_root() == custom

    dead_nested = tmp_path / "ccp999999999"
    dead_nested.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(dead_nested))
    assert temp_dir_cleanup._choose_base_root() == tmp_path


def test_inherited_session_dir_reuses_live_parent_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    live_pid = os.getpid() + 100000
    monkeypatch.setattr(temp_dir_cleanup, "_pid_alive", lambda pid: pid == live_pid)

    live_dir = tmp_path / f"ccp{live_pid}"
    live_dir.mkdir()
    monkeypatch.setenv("TMPDIR", str(live_dir))
    assert temp_dir_cleanup._inherited_session_dir() == live_dir

    dead_dir = tmp_path / "ccp999999999"
    dead_dir.mkdir()
    monkeypatch.setenv("TMPDIR", str(dead_dir))
    assert temp_dir_cleanup._inherited_session_dir() is None

    link = tmp_path / f"ccp{live_pid}_link"
    link.symlink_to(live_dir)
    monkeypatch.setenv("TMPDIR", str(link))
    assert temp_dir_cleanup._inherited_session_dir() is None

    plain = tmp_path / "child-tmp"
    plain.mkdir()
    monkeypatch.setenv("TMPDIR", str(plain))
    assert temp_dir_cleanup._inherited_session_dir() is None


def test_xdist_workers_share_session_dir_and_pass_write_guard_without_tmpdir(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.pop("TMPDIR", None)
    for name in ("CARNIVORE_STATE_DIR", "CLOUDE_STATE_DIR", "CLOUDECODE_STATE_DIR", "LOG_DIRECTORY", "DEFAULT_WORKING_DIR",
                 "CLOUDE_CLAUDE_SETTINGS_PATH", "CLOUDE_CODEX_DIR", "CLOUDE_SHARED_MCP_PATH"):
        env.pop(name, None)
    done = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q", "-n", "2", "-p", "no:cacheprovider",
            "tests/test_home_write_guard.py",
            "-k", "test_guard_allows_a_path_under_the_temp_root or test_app_startup_path_writes_only_into_temp",
        ],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.returncode == 0, done.stdout + "\n" + done.stderr


def test_xdist_clean_run_removes_shared_session_folder(tmp_path: Path) -> None:
    child_tmp = tmp_path / "child-tmp"
    child_tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(child_tmp)}
    for name in ("CARNIVORE_STATE_DIR", "CLOUDE_STATE_DIR", "CLOUDECODE_STATE_DIR", "LOG_DIRECTORY", "DEFAULT_WORKING_DIR",
                 "CLOUDE_CLAUDE_SETTINGS_PATH", "CLOUDE_CODEX_DIR", "CLOUDE_SHARED_MCP_PATH"):
        env.pop(name, None)
    done = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q", "-n", "2", "-p", "no:cacheprovider",
            "tests/test_home_write_guard.py",
            "-k", "test_guard_allows_a_path_under_the_temp_root",
        ],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.returncode == 0, done.stdout + "\n" + done.stderr
    assert _names(child_tmp) == []
