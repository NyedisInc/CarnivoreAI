
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import sqlite3
from contextlib import closing

from src.core.pipeline import contract as C
from src.core.pipeline import plugin_db
from src.core.transcript_contract.lines import parse_range
from src.core.subagents import files
from src.core.timeline import plugin
from src.core.timeline.reader_shadow import ReaderShadows
from tests.helpers import subagent_fixture as fx
from tests.python.timeline.exposure_helpers import CONV, append, build_index
from tests.python.timeline.fold_fixtures import assistant, call, result, user
from tests.python.timeline.head_support import stamp_head

NOW = datetime(2026, 11, 1, 10, 30, tzinfo=timezone.utc)
NOTICE_ID, SYNC_ID, OPEN_ID = "a1000000000000001", "a2000000000000002", "a3000000000000003"
PARKED_NOTE = "<note>This agent stopped with background work of its own still running.</note>"


def _notice(task: str, call_id: str, status: str = "completed", note: str = "") -> str:
    return (f"<task-notification><task-id>{task}</task-id><tool-use-id>{call_id}</tool-use-id>"
            f"<status>{status}</status>{note}</task-notification>")


def parent_records(parked: bool = False) -> List[Dict[str, Any]]:
    return [
        user(0, "prompt", origin={"kind": "human"}, promptSource="typed"),
        assistant(1, [call("c1", "Agent")]),
        result(2, "c1", isAsync=True, agentId=NOTICE_ID, status="async_launched"),
        assistant(3, [call("c2", "Agent")]),
        result(4, "c2", agentId=SYNC_ID, status="completed", agentType="general-purpose"),
        assistant(5, [call("c3", "Agent")]),
        result(6, "c3", isAsync=True, agentId=OPEN_ID, status="async_launched"),
        user(8, _notice(OPEN_ID, "c3", note=PARKED_NOTE) if parked else _notice(NOTICE_ID, "c1"),
             origin={"kind": "task-notification"}),
        assistant(9, [{"type": "text", "text": "reply"}], msg="mz", stop="end_turn"),
    ]


def with_head(records: List[Dict[str, Any]], head: int, fork: bool = False) -> List[Dict[str, Any]]:
    return stamp_head(records, head, CONV, fork)


LATE = "2026-11-01T10:29:30.000Z"


def _agent_lines(agent: str, late: bool = False) -> List[Dict[str, Any]]:
    return [fx.user(agent, "2026-11-01T10:00:01.000Z"), fx.assistant(agent, LATE if late else "2026-11-01T10:00:02.000Z")]


def add_workflow_agent(parent: Path, agent: str) -> None:
    folder = parent.with_suffix("") / "subagents" / "workflows" / "wf_fixture"
    folder.mkdir(parents=True)
    (folder / f"agent-{agent}.meta.json").write_text(json.dumps({"agentType": "worker", "description": "fixture", "spawnDepth": 1}))
    fx._write_lines(folder / f"agent-{agent}.jsonl", _agent_lines(agent))


def build(tmp_path: Path, records: List[Dict[str, Any]], late: Tuple[str, ...] = ()) -> Tuple[Path, Path]:
    files.reset_caches_for_tests()
    parent = tmp_path / "proj" / f"{CONV}.jsonl"
    append(parent, records)
    folder = parent.with_suffix("") / "subagents"
    folder.mkdir(parents=True)
    for agent, call_id in ((NOTICE_ID, "c1"), (SYNC_ID, "c2"), (OPEN_ID, "c3")):
        (folder / f"agent-{agent}.meta.json").write_text(
            json.dumps({"agentType": "worker", "description": "fixture", "spawnDepth": 1, "toolUseId": call_id}))
        fx._write_lines(folder / f"agent-{agent}.jsonl", _agent_lines(agent, agent in late))
    state = tmp_path / "state"
    build_index(state, parent)
    index_agent_files(state, folder)
    return state, parent


def index_agent_files(state: Path, folder: Path) -> None:
    with closing(sqlite3.connect(plugin_db.db_path(state, plugin.TIMELINE), isolation_level=None)) as conn:
        for path in sorted(folder.glob("agent-*.jsonl")):
            data = path.read_bytes()
            rng = parse_range(data, 0, "claude")
            plugin.TIMELINE.on_events(conn, (C.Appended(
                conversation_id=CONV, family="claude", path=str(path.resolve()), file_kind=C.FILE_SUBAGENT, start=0, end=rng.complete_end,
                lines=rng.lines, inherited_start=0, inherited_end=0, lineage=None, trigger="test"),))


def shadows(tmp_path: Path, enabled: bool = True) -> ReaderShadows:
    return ReaderShadows(enabled=lambda: enabled, store_path=lambda: tmp_path / "shadows.json", every=0.0)
