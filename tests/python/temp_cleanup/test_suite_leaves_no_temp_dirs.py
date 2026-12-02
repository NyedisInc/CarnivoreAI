
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
CHILD_MODULE = "tests/python/timeline/test_census.py"


def _leftovers(tmp_path: Path) -> list[str]:
    child_tmp = tmp_path / "child-tmp"
    child_tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(child_tmp)}
    for name in ("CARNIVORE_STATE_DIR", "CLOUDE_STATE_DIR", "CLOUDECODE_STATE_DIR"):
        env.pop(name, None)
    for name in ("LOG_DIRECTORY", "DEFAULT_WORKING_DIR", "CLOUDE_CLAUDE_SETTINGS_PATH", "CLOUDE_CODEX_DIR", "CLOUDE_SHARED_MCP_PATH"):
        env.pop(name, None)
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-n0", "-p", "no:cacheprovider", "--basetemp", str(tmp_path / "base"), CHILD_MODULE],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=600, check=False,
    )
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    return sorted(p.name for p in child_tmp.iterdir())


def test_a_pytest_run_removes_every_temp_dir_it_made(tmp_path: Path) -> None:
    assert _leftovers(tmp_path) == []
