
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Callable

import pytest

from src.core import listing_attention
from src.core.attention.evidence import Evidence, PaneVerdict
from src.core.attention.registry_index import registry_for_session
from src.core.attention.resolve import resolve_attention
from src.core.mcp_health.history import reset_history
from src.core.product_identity import env_names
from src.core.session_status import LIVENESS_LIVE
from src.core.timeline import hot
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


def _transcript(tmp_path: Path) -> str:
    path = tmp_path / f"{CONV}.jsonl"
    write(path, [user(1, "run the agent"), assistant(2, [call("c1", "Agent")]), agent_launch(3, "c1", "a1"), turn_end(4, pending=1)])
    return str(path)


def _fake_fold_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    real = hot.DRIVER.facts_at

    def facts_at(path: str, size: int, **kwargs: object) -> object:
        return dataclasses.replace(real(path, size, **kwargs), blocked_on_tool=FOLD_TOOL)

    monkeypatch.setattr(hot.DRIVER, "facts_at", facts_at)


def _light(facts: object) -> tuple:
    verdict = resolve_attention(Evidence(tmux_liveness=LIVENESS_LIVE, agent_family="claude", transcript=facts, now=NOW, pane=PLAIN_SCREEN,
                                         registry=registry_for_session(tmux_name=None)))
    return (verdict.state, verdict.reason, verdict.tier)


def test_fold_source_serves_the_fold_facts_to_the_light(tmp_path: Path, source: Callable[[str], None],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    source("fold")
    _fake_fold_answer(monkeypatch)
    path = _transcript(tmp_path)

    first = listing_attention._facts_for_path(path, now=NOW)
    again = listing_attention._facts_for_path(path, now=NOW)

    assert first.blocked_on_tool == FOLD_TOOL, "the light still reads the legacy facts under the fold source"
    assert _light(first) != _light(dataclasses.replace(first, blocked_on_tool=None)), "the fold's facts did not move the light"
    assert again is first, "a memo hit served a different answer than the first read"


def test_shadow_source_keeps_serving_the_legacy_facts(tmp_path: Path, source: Callable[[str], None],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    source("shadow")
    _fake_fold_answer(monkeypatch)
    facts = listing_attention._facts_for_path(_transcript(tmp_path), now=NOW)
    assert facts.blocked_on_tool != FOLD_TOOL
    assert hot.PAIRS.find(facts) is not None, "the shadow stopped filing the twin"


def test_legacy_source_files_nothing_and_serves_legacy(tmp_path: Path, source: Callable[[str], None]) -> None:
    source("legacy")
    facts = listing_attention._facts_for_path(_transcript(tmp_path), now=NOW)
    assert hot.PAIRS.find(facts) is None


def test_the_faked_fold_answer_really_moves_the_light(tmp_path: Path, source: Callable[[str], None]) -> None:
    source("shadow")
    legacy = listing_attention._facts_for_path(_transcript(tmp_path), now=NOW)
    moved = dataclasses.replace(legacy, blocked_on_tool=FOLD_TOOL)
    assert _light(legacy) != _light(moved)
