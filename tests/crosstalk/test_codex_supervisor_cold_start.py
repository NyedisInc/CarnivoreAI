
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SUPERVISOR = Path(__file__).resolve().parents[2] / "src" / "core" / "crosstalk" / "codex_supervisor.py"


def test_supervisor_imports_when_run_by_path_from_another_folder(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run(
        [sys.executable, str(SUPERVISOR), "not-json"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )
    assert "ModuleNotFoundError" not in done.stderr, done.stderr
    assert "JSONDecodeError" in done.stderr, done.stderr
