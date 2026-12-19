
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

import pytest

from src.core.pipeline import plugin_db
from src.core.timeline import index, plugin
from tests.python.timeline.t14x_support import CONV, Script, notice

SPAWNER, NESTED, CALL = "aspawner0000000001", "anested00000000002", "toolu_nested"


def _spawner_copy(own_prompt_length: int) -> Tuple[Script, List[Tuple[int, list]]]:
    script, pairs = Script(file_key=SPAWNER, sidechain=True), []

    def do(method: str, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        start = script.offset
        pairs.append((start, getattr(script, method)(*args, **kwargs)))

    do("human")
    do("call", "Agent", CALL, subagent_type="general-purpose")
    do("result", CALL, f"Async agent launched successfully. agentId: {NESTED}", {"isAsync": True, "status": "async_launched", "agentId": NESTED})
    do("human", "own way " + "z" * own_prompt_length)
    do("reply", "words")
    return script, pairs


def _main_notice() -> List[Tuple[int, list]]:
    script, pairs = Script(), []
    for n in range(40):
        pairs.append((script.offset, script.human(f"main prompt {n} " + "m" * 400)))
    pairs.append((script.offset, script.queue("enqueue", notice(NESTED, "completed", tool_use=CALL))))
    return pairs


def _statuses(tmp_path: Path, main_first: bool) -> Dict[str, str]:
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE)
    conv_id = index.conv_id_of(conn, CONV, "claude")
    main_id = index.add_file(conn, conv_id, "/x/main.jsonl", "main", "conversation")
    one = index.add_file(conn, conv_id, f"/x/one/agent-{SPAWNER}.jsonl", SPAWNER, "subagent")
    two = index.add_file(conn, conv_id, f"/x/two/agent-{SPAWNER}.jsonl", SPAWNER, "subagent")
    deliveries = [(main_id, _main_notice()), (one, _spawner_copy(300)[1]), (two, _spawner_copy(700)[1])]
    for file_id, pairs in (deliveries if main_first else deliveries[::-1]):
        for start, events in pairs:
            index.apply_events(conn, conv_id, file_id, events, start)
        conn.commit()
    got = conn.execute("SELECT f.real_path, t.status FROM threads t JOIN files f ON f.file_id = t.file_id WHERE t.thread_kind = 'agent'")
    return {path: status for path, status in got}


@pytest.mark.parametrize("main_first", [True, False])
def test_an_end_in_another_file_does_not_stretch_the_copy_evidence_of_the_launch(tmp_path: Path, main_first: bool) -> None:
    assert _statuses(tmp_path, main_first) == {f"/x/one/agent-{SPAWNER}.jsonl": "completed", f"/x/two/agent-{SPAWNER}.jsonl": "completed"}
