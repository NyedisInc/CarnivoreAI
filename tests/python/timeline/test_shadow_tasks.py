
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.core.session_tasks import reader as tasks_reader
from src.core.session_tasks.reader import TaskReader, TranscriptUnreadable
from src.core.timeline import index_read, shadow_tasks as st
from src.core.timeline.reader_shadow import CLASS_AGREE, CLASS_EMPTY, CLASS_REAL, gate_clean
from tests.python.timeline import shadow_t14c_support as support
from tests.python.timeline.shadow_t14c_support import CONV


def _day(shadows: Any) -> Dict[str, Any]:
    return shadows.snapshot()["days"][0]["consumers"][st.CONSUMER]


def _old(items: Any) -> Dict[str, Dict[str, str]]:
    return st.old_answer((i.id, i.status) for i in items)


def _shadow_once(tmp_path: Path, records: List[Dict[str, Any]], enabled: bool = True):
    state, parent = support.build(tmp_path, records)
    shadows = support.shadows(tmp_path, enabled)
    size = st.begin(parent, shadows=shadows)
    items = TaskReader().read(parent)
    if size is not None:
        st.observe(parent, _old(items), size, state_dir=state, shadows=shadows)
    return shadows, state, parent, items


def _agree(tmp_path: Path, records: List[Dict[str, Any]]) -> Dict[str, str]:
    shadows, _state, _parent, items = _shadow_once(tmp_path, records)
    day = _day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["skips"] == {} and day["excluded"] == {} and gate_clean(day), day
    return {i.id: i.status for i in items}


def test_old_and_timeline_agree_on_a_written_list_by_id(tmp_path: Path) -> None:
    assert _agree(tmp_path, support.tasks_records()) == {"1": "completed", "2": "in_progress", "3": "pending"}


def test_a_list_built_by_calls_agrees_by_id(tmp_path: Path) -> None:
    records = support.incremental_records("create:4", "create:5", "update:4:completed", "update:5:in_progress")
    assert _agree(tmp_path, records) == {"4": "completed", "5": "in_progress"}


def test_a_list_ended_by_an_update_agrees_by_id(tmp_path: Path) -> None:
    assert _agree(tmp_path, support.tasks_records(final="update")) == {"1": "completed", "2": "in_progress", "3": "completed"}


def test_an_unknown_status_item_reads_pending_on_both_sides(tmp_path: Path) -> None:
    records = support.tasks_records()
    records[1] = support.todo_write("t1", "completed", "in_progress", "someday")
    assert _agree(tmp_path, records) == {"1": "completed", "2": "in_progress", "3": "pending"}


def test_an_update_of_an_unknown_task_changes_nothing(tmp_path: Path) -> None:
    records = support.incremental_records("create:1", "update:9:completed")
    assert _agree(tmp_path, records) == {"1": "pending"}


def test_a_deleted_task_leaves_the_list(tmp_path: Path) -> None:
    records = support.incremental_records("create:1", "create:2", "update:1:deleted")
    assert _agree(tmp_path, records) == {"2": "pending"}


def test_a_create_with_no_result_is_no_task(tmp_path: Path) -> None:
    records = support.incremental_records("create:1") + [support.task_create(300, "cx")]
    assert _agree(tmp_path, records) == {"1": "pending"}


def test_a_whole_list_replaces_what_the_calls_before_it_built(tmp_path: Path) -> None:
    records = support.incremental_records("create:7", "write:completed,pending", "create:8")
    assert _agree(tmp_path, records) == {"1": "completed", "2": "pending", "8": "pending"}


def test_a_sidechain_task_call_in_the_main_file_is_not_the_main_chains(tmp_path: Path) -> None:
    records = support.tasks_records()
    records.insert(3, {**support.todo_write("side1", "pending", "pending", "pending", "pending"), "isSidechain": True})
    assert _agree(tmp_path, records) == {"1": "completed", "2": "in_progress", "3": "pending"}


def test_a_dropped_status_is_a_real_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.tasks_records())
    rows = index_read.todo_calls(state, CONV)
    rows[0]["statuses"] = ["pending", "in_progress", "pending"]
    shadows = support.shadows(tmp_path)
    st.compare(shadows, CONV, _old(TaskReader().read(parent)), rows, 200)
    day = _day(shadows)
    assert day["classes"] == {CLASS_REAL: 1} and day["real_fields"] == {st.FIELD_STATUS: 1}
    assert shadows.snapshot()["samples"][0]["keys"] == ["1"]


def test_a_task_on_one_side_only_is_a_real_mismatch(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.tasks_records())
    rows = index_read.todo_calls(state, CONV)
    rows[0]["statuses"] = ["completed", "in_progress"]
    shadows = support.shadows(tmp_path)
    st.compare(shadows, CONV, _old(TaskReader().read(parent)), rows, 200)
    assert _day(shadows)["classes"] == {CLASS_REAL: 1} and _day(shadows)["real_fields"] == {"present": 1}


def test_a_conversation_with_no_task_calls_reads_empty_not_agreement(tmp_path: Path) -> None:
    shadows, _state, _parent, items = _shadow_once(tmp_path, support.tasks_records(final="none"))
    assert items == []
    day = _day(shadows)
    assert day["classes"] == {CLASS_EMPTY: 1} and day["empty"] == 1 and day["comparisons"] == 0 and not gate_clean(day)


def test_a_list_over_the_old_readers_cap_is_excluded(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    rows = [{"off": 1, "t": None, "tool": "TodoWrite", "task_id": None, "status": None, "items": 201, "whole": True, "statuses": ["pending"] * 200}]
    st.compare(shadows, CONV, st.old_answer((str(n), "pending") for n in range(1, 201)), rows, 200)
    assert _day(shadows)["excluded"] == {st.EXCLUDE_CAP: 1} and _day(shadows)["comparisons"] == 0


def test_a_cut_off_call_history_is_excluded_not_compared(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    rows = [{"off": n, "t": None, "tool": "TaskUpdate", "task_id": "1", "status": "completed", "items": 1, "whole": False, "statuses": None}
            for n in range(3, 0, -1)]
    st.compare(shadows, CONV, {"1": {"status": "pending"}}, rows, 200, row_limit=3)
    assert _day(shadows)["excluded"] == {st.EXCLUDE_TRIMMED: 1} and _day(shadows)["comparisons"] == 0
    st.compare(shadows, CONV, {}, rows, 200, row_limit=4)
    assert _day(shadows)["comparisons"] + _day(shadows)["empty"] == 1


def test_an_agent_files_task_calls_are_not_the_main_chains(tmp_path: Path) -> None:
    from contextlib import closing
    import sqlite3

    from src.core.pipeline import contract as C
    from src.core.pipeline import plugin_db
    from src.core.timeline import plugin
    from src.core.transcript_contract.lines import parse_range
    from tests.python.timeline.exposure_helpers import append

    state, parent = support.build(tmp_path, support.tasks_records(final="none"))
    agent = parent.with_suffix("") / "subagents" / "agent-a1.jsonl"
    append(agent, [support.user(0, "go"), support.todo_write("ta", "pending", "pending")])
    data = agent.read_bytes()
    rng = parse_range(data, 0, "claude")
    with closing(sqlite3.connect(plugin_db.db_path(state, plugin.TIMELINE), isolation_level=None)) as conn:
        plugin.TIMELINE.on_events(conn, (C.Appended(conversation_id=CONV, family="claude", path=str(agent.resolve()), file_kind=C.FILE_SUBAGENT,
                                                    start=0, end=rng.complete_end, lines=rng.lines, inherited_start=0, inherited_end=0,
                                                    lineage=None, trigger="test"),))
        assert conn.execute("SELECT COUNT(*) FROM todo_calls").fetchone()[0] == 0, "an agent file writes no call row (the main chain only)"
        agent_file = conn.execute("SELECT file_id, conv_id FROM files WHERE file_key = 'a1'").fetchone()
        conn.execute("INSERT INTO todo_calls (conv_id, file_id, off, n, start_off, tool, items, whole, statuses) VALUES (?, ?, 5, 0, 0, 'TodoWrite', 2, 1, 'pending,pending')",
                     (agent_file[1], agent_file[0]))
    assert index_read.todo_calls(state, CONV, include_inherited=True) == []


def test_not_indexed_behind_and_grown_files_are_skips_never_mismatches(tmp_path: Path) -> None:
    state, parent = support.build(tmp_path, support.tasks_records())
    shadows = support.shadows(tmp_path)
    size = st.begin(parent, shadows=shadows)
    old = st.old_answer([("1", "completed"), ("2", "in_progress"), ("3", "pending")])
    st.observe(parent, old, size, state_dir=tmp_path / "no-index", shadows=shadows)
    st.observe(parent, old, size + 1, state_dir=state, shadows=shadows)
    with parent.open("ab") as handle:
        handle.write(b'{"type":"user"}\n')
    st.observe(parent, old, size, state_dir=state, shadows=shadows)
    day = _day(shadows)
    assert day["skips"] == {st.shadow_common.SKIP_UNINDEXED: 1, st.shadow_common.SKIP_BEHIND: 1, st.shadow_common.SKIP_MOVED: 1}
    assert day["classes"] == {}


def test_off_files_nothing(tmp_path: Path) -> None:
    shadows, _state, _parent, _items = _shadow_once(tmp_path, support.tasks_records(), enabled=False)
    assert shadows.snapshot()["days"] == []


def test_a_refused_transcript_is_counted_once_per_slot(tmp_path: Path) -> None:
    shadows = support.shadows(tmp_path)
    st.unreadable(tmp_path / f"{CONV}.jsonl", shadows=shadows)
    assert _day(shadows)["excluded"] == {st.shadow_common.EXCLUDE_UNREADABLE: 1}


def test_the_reader_takes_the_snapshot_before_the_fold_and_submits_after_it_is_stored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _state, parent = support.build(tmp_path, support.tasks_records())
    steps: List[str] = []
    real_advance = TaskReader._advance_from
    monkeypatch.setattr(st, "begin", lambda path, **_k: steps.append("begin") or 1)
    monkeypatch.setattr(TaskReader, "_advance_from", staticmethod(lambda *a, **k: steps.append("fold") or real_advance(*a, **k)))
    monkeypatch.setattr(st, "submit", lambda path, items, size, **_k: steps.append("submit"))
    reader = TaskReader()
    assert len(reader.read(parent)) == 3 and steps == ["begin", "fold", "submit"]
    assert len(reader.read(parent)) == 3 and steps == ["begin", "fold", "submit"], "a cache hit shadows nothing"


@pytest.mark.parametrize("hook", ["begin", "submit", "unreadable"])
def test_a_shadow_that_raises_leaves_the_old_answer_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hook: str) -> None:
    _state, parent = support.build(tmp_path, support.tasks_records())
    def explode(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("shadow bug")

    monkeypatch.setattr(st, "begin", lambda *a, **k: 1 if hook != "begin" else explode())
    monkeypatch.setattr(st, "submit", explode if hook == "submit" else lambda *a, **k: None)
    monkeypatch.setattr(st, "unreadable", explode)
    if hook == "unreadable":
        with pytest.raises(TranscriptUnreadable):
            TaskReader().read(tmp_path / "missing.jsonl")
    else:
        assert [i.status for i in TaskReader().read(parent)] == ["completed", "in_progress", "pending"]


def test_the_hook_costs_one_boolean_while_the_shadows_are_off(tmp_path: Path) -> None:
    _state, parent = support.build(tmp_path, support.tasks_records())
    assert st.begin(parent) is None and tasks_reader.TaskReader().read(parent)
