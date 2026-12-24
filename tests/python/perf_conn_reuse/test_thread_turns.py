
from __future__ import annotations

import inspect
import sys

from src import main
from src.core.perf_hooks import thread_qos


def test_startup_shortens_the_turn_before_anything_else_runs() -> None:
    before = sys.getswitchinterval()
    try:
        thread_qos.shorten_thread_turns()
        assert abs(sys.getswitchinterval() - 0.001) < 1e-6
    finally:
        sys.setswitchinterval(before)
    body = inspect.getsource(main.lifespan)
    assert 0 < body.index("shorten_thread_turns()") < body.index("boot_runner.start_all(")
