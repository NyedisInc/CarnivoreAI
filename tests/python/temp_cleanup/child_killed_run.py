
from __future__ import annotations

import os
import signal
import tempfile
from pathlib import Path


def test_state_dirs_then_hard_kill() -> None:
    for _ in range(3):
        state = Path(tempfile.mkdtemp())
        (state / "pipeline-plugins").mkdir()
        (state / "pipeline-plugins" / "timeline.db").write_bytes(b"x")
    os.kill(os.getpid(), signal.SIGKILL)
