
from __future__ import annotations

from typing import Optional

import pytest

from src.core.stuck.sleep_timer import parse_sleep_seconds


@pytest.mark.parametrize("command,seconds", [
    ("sleep 5", 5.0), ("/bin/sleep 24240", 24240.0), ("/usr/bin/sleep 1.5", 1.5), ("sleep .5", 0.5), ("sleep 2s", 2.0),
    ("sleep 3m", 180.0), ("sleep 1h", 3600.0), ("sleep 1d", 86400.0), ("sleep 1h 30m 5", 5405.0), ("sleep 0", 0.0),
])
def test_the_real_argument_forms(command: str, seconds: float) -> None:
    assert parse_sleep_seconds(command) == seconds


@pytest.mark.parametrize("command", ["sleep", "sleep infinity", "sleep -1", "sleep 1x", "sleep 1e3", "sleep 5 --help", "sleepy 5", "echo sleep 5", ""])
def test_anything_else_is_not_a_timer(command: str) -> None:
    result: Optional[float] = parse_sleep_seconds(command)
    assert result is None
