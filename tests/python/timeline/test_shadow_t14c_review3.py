
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.core.session_tasks import reader as tasks_reader
from src.core.session_tasks.reader import TaskReader
from src.core.session_tasks.reader import MAX_TASKS
from src.core.timeline import extract_todo, index_read, shadow_tasks as st, shadow_timers as tm
from src.core.timeline.reader_shadow import CLASS_AGREE, gate_clean
from tests.python.timeline import shadow_t14c_support as support
from tests.python.timeline.shadow_t14c_support import CONV
from tests.python.timeline.test_shadow_tasks import _day as tasks_day
from tests.python.timeline.test_shadow_tasks import _old
from tests.python.timeline.test_shadow_timers import _day as timers_day
from tests.python.timeline.test_shadow_timers import _old_index



@pytest.mark.parametrize("fork", [False, True], ids=["resumed", "forked"])
def test_the_tasks_shadow_counts_a_list_written_in_the_copied_head(tmp_path: Path, fork: bool) -> None:
    records = support.tasks_records(final="update")
    state, parent = support.build(tmp_path, records, head=3, fork=fork)
    assert [r["tool"] for r in index_read.todo_calls(state, CONV)] == ["TaskUpdate"]
    assert [r["tool"] for r in index_read.todo_calls(state, CONV, include_inherited=True)] == ["TaskUpdate", "TodoWrite"]
    shadows = support.shadows(tmp_path)
    size = st.begin(parent, shadows=shadows)
    items = TaskReader().read(parent)
    assert {i.id: i.status for i in items} == {"1": "completed", "2": "in_progress", "3": "completed"}
    st.observe(parent, _old(items), size, state_dir=state, shadows=shadows)
    day = tasks_day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["skips"] == {} and day["excluded"] == {} and gate_clean(day), day


@pytest.mark.parametrize("fork", [False, True], ids=["resumed", "forked"])
def test_the_timers_shadow_counts_calls_made_in_the_copied_head(tmp_path: Path, fork: bool) -> None:
    state, parent = support.build(tmp_path, support.timers_records(wakeups=2), head=5, fork=fork)
    assert [r["tool"] for r in index_read.timer_calls(state, CONV)] == ["CronDelete", "CronCreate"]
    assert len(index_read.timer_calls(state, CONV, include_inherited=True)) == 4
    shadows = support.shadows(tmp_path)
    size = tm.begin(CONV, parent, shadows=shadows)
    stats, sleeps = tm.old_stats(_old_index(parent))
    assert stats["ScheduleWakeup"]["calls"] == 2
    tm.observe(CONV, parent, stats, sleeps, size, state_dir=state, shadows=shadows)
    day = timers_day(shadows)
    assert day["classes"] == {CLASS_AGREE: 1} and day["comparisons"] == 1 and gate_clean(day), day



def _create(off: int, res_off: int, task_id: Any = None) -> Dict[str, Any]:
    return {"off": off, "start_off": off - 5, "t": None, "tool": "TaskCreate", "task_id": task_id, "status": "pending", "items": 1, "whole": False,
            "statuses": None, "res_start": res_off - 5, "res_off": res_off, "inherited": False}


def _update(off: int, task_id: str, status: str) -> Dict[str, Any]:
    return {"off": off, "start_off": off - 5, "t": None, "tool": "TaskUpdate", "task_id": task_id, "status": status, "items": 1, "whole": False,
            "statuses": None, "res_start": None, "res_off": None, "inherited": False}


def test_a_created_tasks_fallback_id_is_taken_in_result_order_like_the_old_reader() -> None:
    oldest_first = [_create(10, 50), _create(20, 30), _update(40, "2", "completed")]
    answer, why = st.fold_calls(list(reversed(oldest_first)), cap=200, row_limit=2000)
    assert why is None
    assert answer == {"1": {"status": "pending"}, "2": {"status": "pending"}}


def test_a_create_answered_after_a_whole_list_write_is_dropped_like_the_old_reader() -> None:
    write = {"off": 25, "start_off": 20, "t": None, "tool": "TodoWrite", "task_id": None, "status": None, "items": 1, "whole": True,
             "statuses": ["pending"], "res_start": 26, "res_off": 27, "inherited": False}
    rows = [_create(10, 40, "9"), write]
    answer, why = st.fold_calls(list(reversed(rows)), cap=200, row_limit=2000)
    assert why is None and answer == {"1": {"status": "pending"}}


def test_the_old_reader_and_the_fold_agree_on_a_real_transcript_with_out_of_order_results(tmp_path: Path) -> None:
    def bare_result(second: int, call_id: str) -> Dict[str, Any]:
        return support.user(second, [{"type": "tool_result", "tool_use_id": call_id, "content": "Task # created"}])

    records = [support.user(0, "prompt", origin={"kind": "human"}, promptSource="typed"),
               support.task_create(10, "ca"), support.task_create(11, "cb"), bare_result(12, "cb"),
               support.task_update(13, "cu", "2", "completed"), support.result(14, "cu"), bare_result(15, "ca"),
               support.assistant(20, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn")]
    state, parent = support.build(tmp_path, records)
    shadows = support.shadows(tmp_path)
    size = st.begin(parent, shadows=shadows)
    items = TaskReader().read(parent)
    assert {i.id: i.status for i in items} == {"1": "pending", "2": "pending"}
    st.observe(parent, _old(items), size, state_dir=state, shadows=shadows)
    assert tasks_day(shadows)["classes"] == {CLASS_AGREE: 1}



def test_the_old_readers_task_cap_never_exceeds_the_statuses_the_index_keeps() -> None:
    assert tasks_reader.MAX_TASKS == MAX_TASKS <= extract_todo.MAX_STATUSES



def test_a_warming_old_index_is_not_counted_unreadable(tmp_path: Path) -> None:
    from src.core.session_token_usage.cache import IncrementalCache
    from src.core.timers.index import read_timer_index

    _state, parent = support.build(tmp_path, support.timers_records(wakeups=2))
    assert read_timer_index(parent, cache=IncrementalCache(), slice_bytes=64) is None
    shadows = support.shadows(tmp_path)
    tm.submit(CONV, parent, None, tm.begin(CONV, parent, shadows=shadows), shadows=shadows)
    assert timers_day(shadows)["excluded"] == {tm.EXCLUDE_NOT_READY: 1}


def test_a_transcript_that_cannot_be_opened_is_still_unreadable(tmp_path: Path) -> None:
    _state, parent = support.build(tmp_path, support.timers_records(wakeups=2))
    shadows = support.shadows(tmp_path)
    size = tm.begin(CONV, parent, shadows=shadows)
    parent.unlink()
    tm.submit(CONV, parent, None, size, shadows=shadows)
    assert timers_day(shadows)["excluded"] == {tm.shadow_common.EXCLUDE_UNREADABLE: 1}
