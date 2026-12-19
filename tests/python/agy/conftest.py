
from __future__ import annotations

import pytest

from src.core.agy import login_swap
from src.core.claude_resume_argv import ProcessRow


@pytest.fixture(autouse=True)
def no_real_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(login_swap, "list_process_table", lambda: [ProcessRow(1, 0, "/sbin/launchd")])
