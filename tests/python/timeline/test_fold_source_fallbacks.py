
from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List

import pytest
from structlog.testing import capture_logs

from src.core import listing_attention
from src.core.attention.evidence import Evidence, PaneVerdict
from src.core.attention.registry_index import registry_for_session
from src.core.mcp_health.history import reset_history
from src.core.product_identity import env_names
from src.core.session_status import LIVENESS_LIVE
from src.core.timeline import fold_source, hot
from src.core.timeline.parity import CLASS_REAL, Parity
from src.core.timeline.parity_days import DayStore, DayTally
from tests.python.timeline.fold_fixtures import CONV, NOW, agent_launch, assistant, call, turn_end, user, write

PLAIN_SCREEN = PaneVerdict(permission_dialog=False, question_dialog=False, trust_dialog=False, resting_prompt=False)
FOLD_TOOL = "AskUserQuestion"


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    monkeypatch.setattr(hot, "_switch_on", lambda: True)

    def reset() -> None:
        hot.reset_gate()
        hot.DRIVER.clear()
        hot.PAIRS.clear()
        fold_source.FALLBACKS.drain()
        with listing_attention._FACTS_MEMO_LOCK:
            listing_attention._FACTS_MEMO.clear()

    def set_source(name: str) -> None:
        for env in env_names(hot.STATUS_SOURCE_ENV):
            monkeypatch.setenv(env, name)
        reset()

    reset_history()
    reset()
    yield set_source
    reset()


@pytest.fixture
def path(tmp_path: Path) -> str:
    target = tmp_path / f"{CONV}.jsonl"
    write(target, [user(1, "run the agent"), assistant(2, [call("c1", "Agent")]), agent_launch(3, "c1", "a1"), turn_end(4, pending=1)])
    return str(target)


def _evidence(transcript: object) -> Evidence:
    return Evidence(tmux_liveness=LIVENESS_LIVE, agent_family="claude", registry=registry_for_session(tmux_name=None),
                    transcript=transcript, pane=PLAIN_SCREEN, now=NOW)


def _diverge(monkeypatch: pytest.MonkeyPatch) -> None:
    real = hot.DRIVER.facts_at
    monkeypatch.setattr(hot.DRIVER, "facts_at",
                        lambda p, size, **kw: dataclasses.replace(real(p, size, **kw), blocked_on_tool=FOLD_TOOL))


def _parity(tmp_path: Path) -> Parity:
    return Parity(clock=lambda: datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc), min_comparisons=1, enabled=lambda: True,
                  store_path=lambda: tmp_path / "timeline-parity.json")


def test_fold_failure_falls_back_to_legacy_and_counts_each_reason(path: str, source: Callable[[str], None],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    source("fold")
    real_facts_at = hot.DRIVER.facts_at
    monkeypatch.setattr(hot.DRIVER, "facts_at", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    facts = listing_attention._facts_for_path(path, now=NOW)
    assert facts.found and facts.blocked_on_tool is None
    assert fold_source.FALLBACKS.drain() == {fold_source.REASON_FOLD_ERROR: 1}

    source("fold")
    monkeypatch.setattr(hot.DRIVER, "facts_at", lambda *a, **kw: None)
    listing_attention._facts_for_path(path, now=NOW)
    assert fold_source.FALLBACKS.drain() == {fold_source.REASON_BEHIND: 1}

    source("fold")
    monkeypatch.setattr(hot.DRIVER, "facts_at", real_facts_at)
    listing_attention._facts_for_path(path, now=NOW)
    fold_source.FALLBACKS.drain()
    hot.PAIRS.clear()
    listing_attention._facts_for_path(path, now=NOW)
    assert fold_source.FALLBACKS.drain() == {fold_source.REASON_NOT_INDEXED: 1}


def test_read_error_counts_as_fold_error(path: str, source: Callable[[str], None], monkeypatch: pytest.MonkeyPatch) -> None:
    for exc in (OSError("gone"), ValueError("bad")):
        source("fold")
        monkeypatch.setattr(hot.DRIVER, "facts_at", lambda *a, _e=exc, **kw: (_ for _ in ()).throw(_e))
        assert listing_attention._facts_for_path(path, now=NOW).found
        assert fold_source.FALLBACKS.drain() == {fold_source.REASON_FOLD_ERROR: 1}


def test_chat_off_counts_nothing_so_no_burst_waits_for_the_day_it_returns(path: str, source: Callable[[str], None],
                                                                         monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source("fold")
    monkeypatch.setattr(hot, "_switch_on", lambda: False)
    hot.reset_gate()
    for _ in range(5):
        assert listing_attention._facts_for_path(path, now=NOW).found
    assert fold_source.FALLBACKS.drain() == {}


@pytest.mark.parametrize("name", ["shadow", "legacy"])
def test_other_sources_count_no_fallback(name: str, path: str, source: Callable[[str], None]) -> None:
    source(name)
    facts = listing_attention._facts_for_path(path, now=NOW)
    assert fold_source.FALLBACKS.drain() == {}
    assert facts.blocked_on_tool is None


def test_parity_compares_the_same_pair_when_the_light_carries_the_fold_facts(
        tmp_path: Path, path: str, source: Callable[[str], None], monkeypatch: pytest.MonkeyPatch) -> None:
    source("fold")
    _diverge(monkeypatch)
    shown = listing_attention._facts_for_path(path, now=NOW)
    assert shown.blocked_on_tool == FOLD_TOOL
    fold_source.FALLBACKS.add(fold_source.REASON_BEHIND)
    parity = _parity(tmp_path)

    with capture_logs() as logs:
        parity.on_observation("ses_a", _evidence(shown), "question")

    today = parity.snapshot()["days"][0]
    assert today["comparisons"] == 1 and today["unpaired"] == 0, today
    assert today["classes"].get(CLASS_REAL) == 1, today
    assert today["fold_fallbacks"] == {fold_source.REASON_BEHIND: 1}, today
    real: List[Dict[str, object]] = [entry for entry in logs if entry["event"] == "timeline_parity_real"]
    assert len(real) == 1 and real[0]["log_level"] == "warning", real
    assert real[0]["session_id"] == "ses_a" and real[0]["fields"] == ["blocked_on_tool"]
    assert real[0]["legacy_light"] != real[0]["fold_light"] and real[0]["shown"] == "question"


def test_shadow_keeps_the_real_disagreement_an_info_line(tmp_path: Path, path: str, source: Callable[[str], None],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    source("shadow")
    _diverge(monkeypatch)
    legacy = listing_attention._facts_for_path(path, now=NOW)
    parity = _parity(tmp_path)
    with capture_logs() as logs:
        parity.on_observation("ses_a", _evidence(legacy), "busy")
    real = [entry for entry in logs if entry["event"] == "timeline_parity_real"]
    assert len(real) == 1 and real[0]["log_level"] == "info", real


def test_day_store_keeps_fallback_counts_and_reads_an_older_store(tmp_path: Path) -> None:
    tally = DayTally("2026-12-05")
    tally.fold_fallbacks.update({"not_indexed": 2})
    store = DayStore(lambda: tmp_path / "p.json")
    store.write(store.body([tally]))
    assert store.load()[0].fold_fallbacks == {"not_indexed": 2}

    stored = tally.stored()
    del stored["fold_fallbacks"]
    (tmp_path / "old.json").write_text(json.dumps({"version": 1, "days": [stored]}))
    assert DayStore(lambda: tmp_path / "old.json").load()[0].fold_fallbacks == {}
