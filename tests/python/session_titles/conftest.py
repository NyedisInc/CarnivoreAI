
from __future__ import annotations

from typing import List, Optional

import pytest

from src.core.swarm import lead_identity
from tests.test_claude_rename_retry_apply import _FakeManager

SESSION = "ses_test"


@pytest.fixture(autouse=True)
def lead_rank(monkeypatch) -> List[Optional[str]]:
    rank: List[Optional[str]] = [None]
    monkeypatch.setattr(lead_identity, "resolve_pane", lambda tmux_name, ids: lead_identity.Lead(rank[0]))
    return rank


@pytest.fixture(autouse=True)
def reconnects_restored(monkeypatch) -> None:
    from src.core.session_titles.remote_control_reconnect import RECONNECTS

    monkeypatch.setattr(RECONNECTS, "restored", True)
    monkeypatch.setattr(RECONNECTS, "_write", None)


def live_claude_manager(conn, state_dir) -> _FakeManager:
    manager = _FakeManager(conn, state_dir)
    manager._registry.sessions[SESSION].agent_type = "claude"
    manager._registry.backends[SESSION] = object()
    return manager
