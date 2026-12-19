
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pytest

from src.core.subagents.reader import read_subagents
from src.core.timeline import shadow_subagents as sub
from src.core.timeline.agent_facts import AgentFacts
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_KNOWN, CLASS_REAL
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV
from tests.python.timeline.test_shadow_subagents import NESTED_ID, _day, _nested_case


def parked_day(tmp_path: Path, facts: AgentFacts) -> Dict[str, Any]:
    state, parent = support.build(tmp_path, support.parent_records(parked=True))
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows, facts=facts)
    return _day(shadows)


def test_a_parked_agent_nobody_measured_is_excluded_and_counted_not_a_difference(tmp_path: Path) -> None:
    day = parked_day(tmp_path, AgentFacts())
    assert day["excluded"].get(sub.EXCLUDE_UNMEASURED) == 1 and CLASS_REAL not in day["classes"]


def test_a_parked_agent_whose_work_is_gone_agrees_with_the_old_reader(tmp_path: Path) -> None:
    day = parked_day(tmp_path, AgentFacts(parked_alive=lambda agent: False))
    assert day["classes"] == {CLASS_AGREE: 1}


def test_a_parked_agent_whose_work_is_alive_is_the_declared_parked_difference(tmp_path: Path) -> None:
    day = parked_day(tmp_path, AgentFacts(parked_alive=lambda agent: True))
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {sub.BUG_PARKED: 1}


@pytest.mark.parametrize("old_status,reason", [("running", "no_end_recorded"), ("unknown", "silent")])
def test_a_nested_end_is_known_whether_the_old_row_reads_running_or_quiet(tmp_path: Path, old_status: str, reason: str) -> None:
    result, rows = _nested_case(old_status=old_status, reason=reason)
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {NESTED_ID: "toolu_n"}, frozenset({NESTED_ID}))
    assert _day(shadows)["known"] == {sub.BUG_NESTED_END: 1}


def test_a_quiet_old_agent_against_a_running_timeline_row_is_a_real_difference(tmp_path: Path) -> None:
    result, rows = _nested_case(old_status="unknown", reason="silent", thread_status="running")
    rows["threads"][0]["end_off"] = rows["threads"][0]["end_file_key"] = rows["threads"][0]["ended_at"] = None
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {NESTED_ID: "toolu_n"}, frozenset({NESTED_ID}))
    assert _day(shadows)["classes"] == {CLASS_REAL: 1}


def test_the_tally_hands_the_shadow_the_process_start_it_gave_the_old_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import timedelta

    from src.core.subagents.tally import SubagentTallyCache

    support.build(tmp_path, support.parent_records())
    seen: Dict[str, Any] = {}
    monkeypatch.setattr(sub, "begin", lambda conv, *_a, **_k: sub.Snapshot(0, ()))
    monkeypatch.setattr(sub, "submit", lambda *_a, **k: seen.update(k))
    started = support.NOW - timedelta(hours=1)
    SubagentTallyCache(projects_dir=tmp_path).tally("claude", CONV, str(tmp_path), started, support.NOW)
    assert seen["facts"].process_started_at == started and callable(seen["facts"].parked_alive)
