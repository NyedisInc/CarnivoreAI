
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.core.subagents.reader import read_subagents
from src.core.timeline import index_read, shadow_agent_files, shadow_subagents as sub
from src.core.timeline.agent_facts import AgentFacts
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_KNOWN, CLASS_REAL
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]


def test_old_and_timeline_agree_over_the_same_conversation(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    assert sorted((r.status for r in result.subagents)) == ["done", "done", "running"]
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows)
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["comparisons"] == 1 and day["skips"] == {}
    answer = sub.timeline_answer(index_read.thread_rows(state, CONV))
    assert {row["end"] for row in answer["agents"].values()} == {sub.OPEN, "ended:completed"} and answer["workflows"] == {}


def test_a_dropped_sync_end_is_a_real_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    rows = index_read.thread_rows(state, CONV)
    for thread in rows["threads"]:
        if thread["task_id"] == "c2":
            thread["status"], thread["end_off"] = "running", None
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {support.NOTICE_ID: "c1", support.SYNC_ID: "c2", support.OPEN_ID: "c3"})
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {sub.FIELD_END: 1}
    assert shadows.snapshot()["samples"][0]["keys"] == [support.SYNC_ID]


def test_a_parked_end_is_the_named_old_reader_difference(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records(parked=True))
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    assert {r.id: r.status for r in result.subagents}[support.OPEN_ID] == "done"
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows, facts=AgentFacts(parked_alive=lambda agent: True))
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {sub.BUG_PARKED: 1}


def test_an_unindexed_or_behind_conversation_is_a_skip_never_a_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    sub.observe(CONV, parent, result, snapshot, state_dir=tmp_path / "no-index", shadows=shadows)
    with parent.open("ab") as handle:
        handle.write(b'{"type":"user"}\n')
    sub.observe(CONV, parent, result, sub.begin(CONV, parent, shadows=shadows), state_dir=state, shadows=shadows)
    day = _day(shadows)
    assert day["skips"] == {sub.SKIP_UNINDEXED: 1, sub.SKIP_BEHIND: 1} and day["classes"] == {}


def test_the_tally_takes_the_snapshot_before_the_read_and_submits_after_it_is_stored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.subagents import tally as tally_module
    from src.core.subagents.tally import SubagentTallyCache

    support.build(tmp_path, support.parent_records())
    steps: List[str] = []
    real_read = tally_module.read_marked
    monkeypatch.setattr(sub, "begin", lambda conv, *_a, **_k: steps.append("begin") or sub.Snapshot(0, ()))
    monkeypatch.setattr(tally_module, "read_marked", lambda *a, **k: steps.append("read") or real_read(*a, **k))
    monkeypatch.setattr(sub, "submit", lambda conv, parent, result, snapshot, **_k: steps.append("submit"))
    cache = SubagentTallyCache(projects_dir=tmp_path)
    tally = cache.tally("claude", CONV, str(tmp_path), None, support.NOW)
    assert steps == ["begin", "read", "submit"] and (tally.running, tally.total) == (1, 3)
    assert cache.tally("claude", CONV, str(tmp_path), None, support.NOW) is tally and steps.count("read") == 1, "a cache hit shadows nothing"


def test_an_end_notice_with_no_tool_use_id_joins_by_agent_id(tmp_path: Path) -> None:
    records = support.parent_records()
    records[7] = support.user(8, f"<task-notification><task-id>{support.NOTICE_ID}</task-id><status>completed</status>"
                                 "</task-notification>", origin={"kind": "task-notification"})
    state, parent = support.build(tmp_path, records)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, index_read.thread_rows(state, CONV), {})
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["skips"] == {}


def test_the_parked_flag_comes_from_the_thread_row_not_a_second_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, support.parent_records(parked=True))
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    rows = index_read.thread_rows(state, CONV, facts=AgentFacts(parked_alive=lambda agent: True))
    assert [t["parked"] for t in rows["threads"] if t["task_id"] == "c3"] == [True]
    assert not hasattr(sub, "_parked_ids")
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {support.NOTICE_ID: "c1", support.SYNC_ID: "c2", support.OPEN_ID: "c3"})
    assert _day(shadows)["known"] == {sub.BUG_PARKED: 1}


@pytest.mark.parametrize("fork", [False, True], ids=["resumed", "forked"])
def test_the_copied_head_of_a_resumed_or_forked_file_is_part_of_what_the_shadow_compares(tmp_path: Path, fork: bool) -> None:
    records = support.with_head(support.parent_records(), head=7, fork=fork)
    state, parent = support.build(tmp_path, records)
    assert index_read.thread_rows(state, CONV)["threads"] == []
    assert len(index_read.thread_rows(state, CONV, include_inherited=True)["threads"]) == 3
    shadows = support.shadows(tmp_path)
    snapshot = sub.begin(CONV, parent, shadows=shadows)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    assert sorted(r.status for r in result.subagents) == ["done", "done", "running"]
    sub.observe(CONV, parent, result, snapshot, state_dir=state, shadows=shadows)
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["comparisons"] == 1 and day["skips"] == {}



NESTED_ID, SPAWNER_FILE = "a9000000000000009", "a8000000000000008"


def _nested_case(old_status: str = "unknown", reason: str = "silent", file_key: str = SPAWNER_FILE, thread_status: str = "completed") -> Any:
    from types import SimpleNamespace

    row = SimpleNamespace(id=NESTED_ID, status=old_status, status_reason=reason, end_status=None, last_activity_at="2026-01-01T00:00:09Z", started_at=None)
    result = SimpleNamespace(subagents=[row], counts=SimpleNamespace(total=1, listed=1))
    thread = {"kind": "agent", "task_id": "toolu_n", "tool_use_id": "toolu_n", "agent_id": NESTED_ID, "start_off": 5, "end_off": 90,
              "status": thread_status, "file_key": file_key, "end_file_key": file_key, "parked": False, "inherited": False,
              "ended_at": "2026-01-01T00:00:10Z"}
    return result, {"threads": [thread], "todo": None}


def test_a_nested_agents_end_the_old_reader_could_not_find_is_a_declared_bug(tmp_path: Path) -> None:
    result, rows = _nested_case()
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {NESTED_ID: "toolu_n"}, frozenset({NESTED_ID}))
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {sub.BUG_NESTED_END: 1}


@pytest.mark.parametrize("reason", ["silent", "process_restarted"])
def test_a_nested_end_is_known_whichever_clock_reason_the_old_row_carries(tmp_path: Path, reason: str) -> None:
    result, rows = _nested_case(reason=reason)
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {NESTED_ID: "toolu_n"}, frozenset({NESTED_ID}))
    day = _day(shadows)
    assert day["classes"] == {CLASS_KNOWN: 1} and day["known"] == {sub.BUG_NESTED_END: 1}


@pytest.mark.parametrize("case", ["meta_has_parent", "thread_in_main", "thread_still_open", "old_row_running"])
def test_the_nested_class_needs_every_part_of_its_proof(tmp_path: Path, case: str) -> None:
    kwargs = {"meta_has_parent": {}, "thread_in_main": {"file_key": "main"}, "thread_still_open": {"thread_status": "running", "old_status": "running", "reason": "no_end_recorded"},
              "old_row_running": {"old_status": "running", "reason": ""}}[case]
    result, rows = _nested_case(**kwargs)
    if case == "thread_still_open":
        rows["threads"][0]["end_off"] = None
    unparented = frozenset() if case == "meta_has_parent" else frozenset({NESTED_ID})
    shadows = support.shadows(tmp_path)
    sub.compare(shadows, CONV, result, rows, {NESTED_ID: "toolu_n"}, unparented)
    day = _day(shadows)
    if case == "thread_still_open":
        assert day["classes"] == {CLASS_AGREE: 1}
    else:
        assert day["classes"] == {CLASS_REAL: 1} and day.get("known", {}) == {}


def test_agent_facts_names_the_agents_whose_meta_has_no_spawner(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    folder = parent.with_suffix("") / "subagents"
    meta = folder / f"agent-{support.SYNC_ID}.meta.json"
    meta.write_text('{"agentType": "worker", "description": "fixture", "spawnDepth": 2, "toolUseId": "c2", "parentAgentId": "%s"}' % support.NOTICE_ID)
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    facts = sub.agent_facts(parent, result)
    assert facts is not None
    _calls, unparented = facts
    assert unparented == {support.NOTICE_ID, support.OPEN_ID}


def test_an_unreadable_agents_folder_is_files_unreadable_never_every_agent_a_workflow_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, parent = support.build(tmp_path, support.parent_records())
    result = read_subagents(parent, conversation_uuid=CONV, now=support.NOW)
    monkeypatch.setattr(shadow_agent_files, "folder_names", lambda folder: None)
    assert sub.agent_facts(parent, result) is None
