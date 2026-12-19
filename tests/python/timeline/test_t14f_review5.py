
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List

import pytest
from structlog.testing import capture_logs

from src.core.pipeline import contract as C
from src.core.pipeline import plugin_db
from src.core.timeline import index_agent_ends, plugin
from src.core.transcript_contract.lines import parse_range
from tests.python.timeline import order_matrix as om
from tests.python.timeline.exposure_helpers import CONV, append
from tests.python.timeline.fold_fixtures import assistant, call, enqueue, result, user
from tests.python.timeline.order_matrix import MAIN, end, human, launch, send

A, F = "a5555555555555555", "aspawner0000000001"
RESUMES = 40


def _resumed_main(resumes: int) -> List[Dict[str, Any]]:
    records = [user(0, "prompt", origin={"kind": "human"}, promptSource="typed"), assistant(1, [call("toolu_L", "Agent")]),
               result(2, "toolu_L", isAsync=True, agentId=A, status="async_launched")]
    for i in range(resumes):
        sent = {"type": "tool_use", "id": f"toolu_s{i}", "name": "SendMessage", "input": {"to": A, "message": "go on"}}
        records += [assistant(3 + 4 * i, [sent]), result(4 + 4 * i, f"toolu_s{i}", success=True),
                    enqueue(5 + 4 * i, A, f"toolu_s{i}"), enqueue(6 + 4 * i, A, f"toolu_s{i}")]
    return records


def _deliver(tmp_path: Path, path: Path, file_kind: str) -> sqlite3.Connection:
    db = plugin_db.db_path(tmp_path / "state", plugin.TIMELINE)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, isolation_level=None)
    plugin.TIMELINE.migrate(conn, 0)
    data = path.read_bytes()
    rng = parse_range(data, 0, "claude")
    plugin.TIMELINE.on_events(conn, (C.Appended(conversation_id=CONV, family="claude", path=str(path.resolve()), file_kind=file_kind, start=0,
                                                end=rng.complete_end, lines=rng.lines, inherited_start=0, inherited_end=0, lineage=None,
                                                trigger="test"),))
    return conn


def test_one_file_delivery_resolves_its_agent_ends_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[int] = []
    real = index_agent_ends.resolve
    monkeypatch.setattr(index_agent_ends, "resolve", lambda conn, conv_id, keys: (calls.append(len(keys)), real(conn, conv_id, keys))[1])
    main = tmp_path / "proj" / f"{CONV}.jsonl"
    append(main, _resumed_main(RESUMES))
    with closing(_deliver(tmp_path, main, C.FILE_CONVERSATION)) as conn:
        rows = conn.execute("SELECT tool_use_id, status FROM threads WHERE thread_kind = 'agent'").fetchall()
    assert len(calls) == 1 and rows == [("toolu_L", "completed")]


def test_the_closure_walk_logs_a_warning_when_it_stops_at_its_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(index_agent_ends, "_MAX_ROUNDS", 1)
    steps = human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A) + end(A, "failed", "toolu_r2")
    with capture_logs() as logs:
        om.deliver_all(steps, range(len(steps)))
    hits = [entry for entry in logs if entry["event"] == "timeline_agent_closure_capped"]
    assert hits and hits[0]["log_level"] == "warning" and hits[0]["rounds"] == 1 and hits[0]["ids"] > 0


def test_the_closure_walk_is_quiet_when_it_settles(monkeypatch: pytest.MonkeyPatch) -> None:
    steps = human() + launch(MAIN, "toolu_L", A) + end(A, tool_use="toolu_L") + launch(F, "toolu_r2", A) + end(A, "failed", "toolu_r2")
    with capture_logs() as logs:
        om.deliver_all(steps, range(len(steps)))
    assert not [entry for entry in logs if entry["event"] == "timeline_agent_closure_capped"]


@pytest.mark.parametrize("sender", [MAIN, F])
def test_a_sendmessage_call_is_stored_in_exactly_one_table(sender: str) -> None:
    steps = human() + human(F) + launch(F, "toolu_L", A) + end(A, tool_use="toolu_L") + send(sender, "toolu_S", A) + end(A, "failed", "toolu_S")
    rig = om.deliver_all(steps, range(len(steps)))
    count = {table: rig.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE tool_use_id = 'toolu_S'").fetchone()[0]
             for table in ("send_calls", index_agent_ends.SENDS_TABLE)}
    assert count == ({"send_calls": 1, "agent_sends": 0} if sender == MAIN else {"send_calls": 0, "agent_sends": 1})
    assert rig.agents() == [("toolu_L", "failed")]
