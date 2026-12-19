
from __future__ import annotations

import json

from src.core.session_tasks import reader as task_reader
from src.core.subagents import parent_index
from src.core.timeline import extract_todo, notices
from src.core.timeline.context import ExtractContext, LineScope
from src.core.timeline.extract import extract_line, extract_record
from src.core.timeline.model import Kind, Pos
from tests.python.timeline.t14x_support import CONV, Script, notice


def test_the_restated_patterns_equal_the_legacy_readers() -> None:
    assert notices.NOTICE_BLOCK_RE.pattern == parent_index._NOTIFICATION_RE.pattern
    assert notices.TASK_ID_RE.pattern == parent_index._TASK_ID_RE.pattern
    assert notices.PARKED_NOTE_RE.pattern == parent_index._PARKED_NOTE_RE.pattern
    assert notices.ASYNC_LAUNCH_TEXT == parent_index.ASYNC_LAUNCH_TEXT
    assert notices.NOTICE_MARK == parent_index._NOTIFICATION_MARK
    assert extract_todo.CREATED_RE.pattern == task_reader._CREATED_RE.pattern


def test_a_block_names_what_parent_index_names() -> None:
    text = notice("a1", extra="<note>This agent stopped with background work of its own still running.</note>") + notice(
        "b1", "failed")
    legacy = list(parent_index._notifications(text))
    blocks = notices.notice_blocks(text)
    assert [(task, block.status) for block in blocks for task in block.task_ids] == legacy
    assert {task for block in blocks if block.parked for task in block.task_ids} == parent_index._parked_task_ids(text)


def _scope(raw: bytes | None) -> LineScope:
    return LineScope(ExtractContext(conv=CONV), {}, Pos(conv=CONV, offset=1, serial="s"), raw)


def test_the_prefilter_skips_only_when_the_bytes_cannot_hold_the_mark() -> None:
    assert _scope(None).may_hold(b"<task-notification>") is True
    assert _scope(b'{"type":"user"}').may_hold(b"<task-notification>") is False
    assert _scope(b'{"content":"<task-notification>"}').may_hold(b"<task-notification>") is True


def test_the_enqueue_end_is_found_with_or_without_the_raw_bytes() -> None:
    script = Script()
    script.human()
    record = {"type": "queue-operation", "operation": "enqueue", "content": notice("zz1"),
              "timestamp": "2026-01-01T00:00:09.000Z"}
    pos = Pos(conv=CONV, offset=99, serial="s")
    with_raw = extract_record(script.ctx, record, pos, json.dumps(record).encode())
    without = extract_record(script.ctx, record, pos)
    assert [(e.kind, e.data) for e in with_raw] == [(e.kind, e.data) for e in without]
    assert [e.kind for e in without] == [Kind.QUEUE, Kind.BG_END]


def test_a_workflow_launch_is_learned_through_extract_line_and_survives_a_fork_head() -> None:
    from src.core.timeline.extract_message import learn_inherited

    launch = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": (
        "Workflow launched in background. Task ID: w9\nTranscript dir: /p/subagents/workflows/wf_z")}]},
        "toolUseResult": {"status": "async_launched", "taskType": "local_workflow", "taskId": "w9"}}
    live = Script()
    live.call("Workflow", "t1")
    live.feed(launch)
    assert live.ctx.workflows == {"w9": "wf_z"}
    inherited = ExtractContext(conv=CONV)
    learn_inherited(inherited, launch)
    assert inherited.workflows == {"w9": "wf_z"}
    assert extract_line(live.ctx, b'{"type":"mode"}', 5) == []
