
from __future__ import annotations

from typing import Optional

from src.core.timeline import index_agent_ends as ia
from src.core.timeline.model import STATUS_RUNNING

AGENT, SEND = "a1", "toolu_send"
AT = "2026-12-01T10:00:09.000Z"


def _run(file_id: int, key: str, call: str = "toolu_launch") -> ia.Run:
    return ia.Run(file_id, file_id, AGENT, call, AGENT, 10, None, (int(key != "main"), key, f"/x/{file_id}.jsonl"))


def _end(file_id: int, scope: int) -> ia.End:
    return ia.End(file_id, 50, AGENT, SEND, AT, "completed", False, scope, (0, "main", f"/x/{file_id}.jsonl"))


def _status(run: ia.Run, ends: list, sends: Optional[set] = None) -> str:
    return ia.assign([run], ends, {"toolu_launch"}, sends if sends is not None else {SEND})[run.rowid].status


def test_an_end_read_in_copy_a_does_not_close_the_run_of_a_diverged_copy_b() -> None:
    assert _status(_run(2, "main"), [_end(1, ia.SCOPE_OTHER)]) == STATUS_RUNNING


def test_an_end_read_in_main_still_closes_a_nested_agent_launched_in_a_spawners_file() -> None:
    assert _status(_run(2, "aspawner0000000001"), [_end(1, ia.SCOPE_OTHER)]) == "completed"
