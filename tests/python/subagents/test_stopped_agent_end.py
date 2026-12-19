
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from src.core.session_token_usage.cache import IncrementalCache
from src.core.stuck import process_facts as pf
from src.core.stuck.detectors import parked_waits
from src.core.stuck.facts import ParkedFact, StuckInputs
from src.core.subagents.parent_index import (
    RecordedEnd, decode_index, encode_index, parked_agent_ids, read_completion_index,
)
from src.core.subagents.parked_launches import OpenLaunch

AGENT = "a0b1c2d3e4f5a6b7c"
OTHER = "a9988776655443322"
PARKED_AT = "2026-12-12T18:02:57.000Z"
STOP_AT = "2026-12-12T18:03:04.000Z"
LABEL = "Build terminal/chat pane switch"
NOTICE = ("<task-notification><task-id>%s</task-id><status>completed</status>"
          "<summary>Agent \"x\" is waiting on its own background work</summary>"
          "<note>This agent stopped with background work of its own still running.</note></task-notification>")


def _notice(agent: str, at: str, parked: bool = True) -> Dict[str, Any]:
    text = NOTICE % agent if parked else NOTICE.replace("<note>", "<x>").replace("</note>", "</x>") % agent
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": at, "content": text}


def _stop(agent: str, at: str, *, task_type: str = "local_agent", ok: bool = True) -> Dict[str, Any]:
    message = {"role": "user", "content": [{"tool_use_id": "toolu_1", "type": "tool_result", "content": "stopped",
                                            **({} if ok else {"is_error": True})}]}
    result: Any = ({"message": "Successfully stopped task: %s (%s)" % (agent, LABEL), "task_id": agent,
                    "task_type": task_type, "command": LABEL} if ok
                   else "Error: Task %s is not running (status: completed)" % agent)
    return {"type": "user", "timestamp": at, "message": message, "toolUseResult": result}


def _index(tmp_path: Path, records: List[Dict[str, Any]]):
    path = tmp_path / "u.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return read_completion_index(path, cache=IncrementalCache())


def test_a_successful_stop_ends_a_parked_agent(tmp_path):
    index = _index(tmp_path, [_notice(AGENT, PARKED_AT), _stop(AGENT, STOP_AT)])
    assert parked_agent_ids(index, [AGENT]) == frozenset()
    assert index.by_agent_id[AGENT].status == "stopped"


def test_a_failed_stop_changes_nothing(tmp_path):
    records = [_notice(AGENT, PARKED_AT), _stop(AGENT, STOP_AT, ok=False)]
    assert parked_agent_ids(_index(tmp_path, records), [AGENT]) == {AGENT}
    wrong_text = _stop(AGENT, STOP_AT)
    wrong_text["toolUseResult"]["message"] = "Task %s is not running" % AGENT
    assert parked_agent_ids(_index(tmp_path, [_notice(AGENT, PARKED_AT), wrong_text]), [AGENT]) == {AGENT}


def test_a_stop_of_a_shell_or_another_agent_leaves_this_one_parked(tmp_path):
    records = [_notice(AGENT, PARKED_AT), _stop(AGENT, STOP_AT, task_type="local_bash"), _stop(OTHER, STOP_AT)]
    assert parked_agent_ids(_index(tmp_path, records), [AGENT, OTHER]) == {AGENT}


def test_an_agent_parked_again_after_a_stop_is_parked(tmp_path):
    later = "2026-12-12T18:10:00.000Z"
    records = [_notice(AGENT, PARKED_AT), _stop(AGENT, STOP_AT), _notice(AGENT, later)]
    assert parked_agent_ids(_index(tmp_path, records), [AGENT]) == {AGENT}


def test_a_stop_before_a_park_does_not_end_it(tmp_path):
    records = [_stop(AGENT, "2026-12-12T18:00:00.000Z"), _notice(AGENT, PARKED_AT)]
    assert parked_agent_ids(_index(tmp_path, records), [AGENT]) == {AGENT}


def test_the_stop_survives_the_persisted_encoding(tmp_path):
    index = _index(tmp_path, [_notice(AGENT, PARKED_AT), _stop(AGENT, STOP_AT)])
    assert parked_agent_ids(decode_index(encode_index(index)), [AGENT]) == frozenset()


def test_the_cached_index_key_moved_with_this_rule():
    from src.core.subagents.parent_index import index_spec
    assert index_spec("x").manual_version >= 4


def test_the_parked_fact_carries_the_agent_meta_description(tmp_path, monkeypatch):
    parent = tmp_path / "u.jsonl"
    parent.write_text("")
    directory = tmp_path / "u" / "subagents"
    directory.mkdir(parents=True)
    (directory / ("agent-%s.meta.json" % AGENT)).write_text(json.dumps({"agentType": "general-purpose", "description": LABEL}))
    now = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)
    parked_at = now - timedelta(hours=1)
    launches = [(OpenLaunch(AGENT, "shell", "b1", parked_at), False)]
    monkeypatch.setattr(pf, "conversation_launches", lambda path: launches)
    monkeypatch.setattr(pf, "read_owner_state", lambda *a, **k: ({AGENT: "parked"}, {AGENT: parked_at}))
    facts = pf.read_slow_facts(claude_pid=None, snapshot=None, transcript_path=parent,
                               process_started_at=None, now=now)
    assert [(f.agent_id, f.description) for f in facts.parked] == [(AGENT, LABEL)]


def test_the_label_is_the_description_and_the_mark_key_stays_the_agent_id():
    now = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)
    since = now - timedelta(hours=2)
    named = parked_waits(StuckInputs(now=now, parked=(ParkedFact(AGENT, since, LABEL, ()),)))
    bare = parked_waits(StuckInputs(now=now, parked=(ParkedFact(AGENT, since, None, ()),)))
    assert named[0].detail == LABEL and bare[0].detail == AGENT
    assert LABEL in named[0].match_text and AGENT in named[0].match_text
    assert named[0].identity == bare[0].identity and named[0].ident == bare[0].ident
