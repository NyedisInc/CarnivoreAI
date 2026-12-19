
from __future__ import annotations

from typing import Any, Dict, List

import pytest

JOB_FAILED_EVENT = "timeline_reader_shadow_job_failed"
GUARD_ERROR = "OutsideTempWriteError"


class LogSpy:

    def __init__(self, real: Any, failures: List[Dict[str, Any]]) -> None:
        self._real, self.failures = real, failures

    def warning(self, event: str, *args: Any, **kwargs: Any) -> Any:
        if event == JOB_FAILED_EVENT:
            self.failures.append({"event": event, "error": kwargs.get("error")})
        return self._real.warning(event, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def fail_on_guard_hits(failures: List[Dict[str, Any]]) -> None:
    hits = [event for event in failures if event["error"] == GUARD_ERROR]
    if hits:
        pytest.fail(f"a shadow job hit the test write guard ({GUARD_ERROR}, {len(hits)}x): the test wrote outside a temp root and the worker logged it", pytrace=False)
