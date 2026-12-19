
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent

SUBJECT = "tests/test_docs_index.py"

_FLOOD_LINE = re.compile(r"pytest_asyncio/plugin\.py:\d+: (\d+) warnings?")
_COLLECTED = re.compile(r"(\d+) tests? collected")


def _collect(*extra: str) -> tuple[int, int, str]:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:xdist",
            *extra,
            SUBJECT,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    collected = _COLLECTED.search(out)
    assert collected, f"no 'tests collected' line, so nothing was measured:\n{out}"
    flood = sum(int(m) for m in _FLOOD_LINE.findall(out))
    return int(collected.group(1)), flood, out


def test_collection_is_quiet_without_warning_suppression() -> None:
    collected, flood, out = _collect("-o", "filterwarnings=")
    assert collected > 0, out
    assert flood == 0, f"{flood} pytest-asyncio warnings while collecting {collected} tests:\n{out}"
