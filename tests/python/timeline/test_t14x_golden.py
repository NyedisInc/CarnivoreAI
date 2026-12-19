
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from src.core.session_token_usage.cache import IncrementalCache
from src.core.subagents import parent_index
from src.core.timeline.model import Kind
from tests.python.timeline.conftest import FIXTURES, run_fixture

SIZES = {"bytes", "chars"}


def _rows(manifest: Dict[str, Dict[str, Any]], name: str) -> List[Tuple[int, str, str, Dict[str, Any]]]:
    return [(line, event.thread, event.kind.value, {k: v for k, v in event.data.items() if k not in SIZES})
            for line, (_record, events) in enumerate(run_fixture(manifest[name]), start=1) for event in events]


def test_the_t14x_conversation_golden(manifest: Dict[str, Dict[str, Any]]) -> None:
    shown = {"subagent_end", "bg_end", "bg_start", "todo", "harness_prompt", "command", "prompt"}
    rows = [(line, kind, data) for line, _t, kind, data in _rows(manifest, "t14x_cases")
            if kind in shown or (kind == "tool_call" and "skill" in data) or (kind == "tool_result" and "success" in data)]
    assert rows == [
        (1, "prompt", {"origin": "human", "origin_source": "harness", "typed": True, "plain": True}),
        (3, "subagent_end", {"agent_id": "a1sync", "tool_use_id": "toolu_s1", "status": "completed", "via": "result"}),
        (6, "subagent_end", {"agent_id": "a2bg", "status": "completed", "via": "enqueue", "parked": True}),
        (7, "subagent_end", {"agent_id": "a2bg", "status": "completed", "via": "enqueue"}),
        (10, "bg_start", {"task_id": "w1fixture", "tool_use_id": "toolu_w1", "bg_kind": "workflow", "workflow": "wf_fix1"}),
        (11, "bg_end", {"task_id": "w1fixture", "bg_kind": "workflow", "status": "completed", "via": "notification",
                        "workflow": "wf_fix1"}),
        (12, "todo", {"op": "write", "count": 2, "pending": 1, "in_progress": 1, "statuses": ["pending", "in_progress"]}),
        (14, "todo", {"op": "create", "count": 1}),
        (15, "todo", {"op": "created", "task_id": "7", "status": "pending"}),
        (16, "todo", {"op": "update", "count": 1, "task_id": "7", "status": "completed"}),
        (18, "tool_call", {"tool_use_id": "toolu_k1", "name": "Skill", "skill": "fixture-skill"}),
        (21, "tool_result", {"tool_use_id": "toolu_m1", "name": "SendMessage", "ok": True, "success": True}),
        (22, "harness_prompt", {"shape": "resume"}),
        (24, "prompt", {"origin": "other_tag", "origin_source": "text", "typed": True, "plain": False}),
        (24, "command", {"name": "/fixture-cmd", "part": "invocation", "via": "user"}),
    ]


def test_the_spawner_file_golden(manifest: Dict[str, Dict[str, Any]]) -> None:
    rows = [(line, thread, kind, data) for line, thread, kind, data in _rows(manifest, "t14x_spawner")
            if kind in ("subagent_end", "bg_end")]
    assert rows == [(3, "agent:a4spawn", "subagent_end", {"tool_use_id": "toolu_n1", "via": "result"})]


def _event_ends(manifest: Dict[str, Dict[str, Any]], name: str) -> Dict[str, Set[str]]:
    found: Dict[str, Set[str]] = {"agent": set(), "tool_use": set(), "workflow": set(), "parked": set()}
    for _record, events in run_fixture(manifest[name]):
        for event in events:
            if event.kind not in (Kind.SUBAGENT_END, Kind.BG_END):
                continue
            data = event.data
            agent = data.get("agent_id") or data.get("task_id")
            if agent:
                found["agent"].add(agent)
            if data.get("tool_use_id"):
                found["tool_use"].add(data["tool_use_id"])
            if data.get("workflow"):
                found["workflow"].add(data["workflow"])
            if data.get("parked") and agent:
                found["parked"].add(agent)
    return found


def test_the_ends_equal_what_parent_index_proves(manifest: Dict[str, Dict[str, Any]], tmp_path: Path) -> None:
    main, spawner = tmp_path / "main.jsonl", tmp_path / "spawner.jsonl"
    shutil.copy(FIXTURES / manifest["t14x_cases"]["file"], main)
    shutil.copy(FIXTURES / manifest["t14x_spawner"]["file"], spawner)
    old = parent_index.read_completion_index(main, cache=IncrementalCache(), slice_bytes=1 << 40)
    old_nested = parent_index.read_completion_index(spawner, cache=IncrementalCache(), slice_bytes=1 << 40, spawner=True)
    assert old is not None and old_nested is not None
    new, new_nested = _event_ends(manifest, "t14x_cases"), _event_ends(manifest, "t14x_spawner")
    assert set(old.by_agent_id) == new["agent"]
    assert set(old.by_tool_use) == new["tool_use"]
    assert set(old.by_workflow) == new["workflow"]
    assert {a for a, end in old.by_agent_id.items() if end.parked} == set()
    assert "a2bg" in new["parked"]
    assert set(old_nested.by_tool_use) == new_nested["tool_use"]
