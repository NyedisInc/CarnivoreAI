
from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest
from unittest.mock import MagicMock

from src.core.attention.evidence import Evidence, FAMILY_CLAUDE
from src.core.attention.registry_record import parse_registry_record
from src.core.attention.transcript_facts import FACTS_FOUND, TranscriptFacts
from src.core.attention.ledger import AttentionLedger
from src.core.attention.watcher import AttentionWatcher, WatchTarget
from src.core.session_status import LIVENESS_LIVE


@pytest.mark.asyncio
async def test_the_observation_hook_that_raises_the_stuck_toast_runs_on_the_loop_not_the_reader_thread():
    loop_thread, seen = threading.get_ident(), {}

    def read(target, now):
        seen["read"] = threading.get_ident()
        return Evidence(
            tmux_liveness=LIVENESS_LIVE, agent_family=FAMILY_CLAUDE, now=datetime.now(timezone.utc),
            registry=parse_registry_record(None, path_pid=None),
            transcript=TranscriptFacts(verdict=FACTS_FOUND), pane=None)

    watcher = AttentionWatcher(
        list_targets=lambda: [WatchTarget("ses_1", "k1")], read_evidence=read, raise_toast=MagicMock(),
        set_unread=MagicMock(), on_busy_edge=MagicMock(), ledger=AttentionLedger(),
        on_observation=lambda target, observation: seen.__setitem__("observe", threading.get_ident()))
    await watcher.tick_once()
    assert seen["read"] != loop_thread
    assert seen["observe"] == loop_thread
