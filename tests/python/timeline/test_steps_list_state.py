
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from src.core.timeline import step_scan
from tests.python.timeline.exposure_helpers import CONV, append
from tests.python.timeline.fold_fixtures import assistant, esc
from tests.python.timeline.fold_fixtures import user as fold_user
from tests.python.timeline.steps_support import answer, calls, step_ids, tu


def _url(path: str) -> str:
    return f"/api/v1/sessions/ses_1/timeline/{path}"


def _list(client: Any, ids: List[str]) -> Dict[str, Dict[str, Any]]:
    body = client.get(_url("steps"), params={"ids": ",".join(ids)}).json()
    return {entry["id"]: entry for entry in body["steps"]}


def _detail(client: Any, event_id: str) -> Dict[str, Any]:
    return client.get(_url(f"steps/{event_id}")).json()


def _mixed(main: Any) -> None:
    append(main, [calls(1, tu("ok", "Read", file_path="/a")), answer(2, "ok", "fine"),
                  calls(3, tu("bad", "Bash", command="false")), answer(5, "bad", "boom", error=True),
                  calls(6, tu("int", "Bash", command="sleep 1")), esc(7, tool=True), fold_user(8, "next"),
                  calls(9, tu("run", "Bash", command="sleep 9"))])


def test_one_request_answers_done_failed_interrupted_and_running_with_their_times(api) -> None:
    client, main = api
    _mixed(main)
    ids = step_ids(client, _url)
    got = _list(client, list(ids.values()))
    assert [got[ids[c]]["state"] for c in ("ok", "bad", "int", "run")] == ["done", "failed", "interrupted", "running"]
    done, bad = got[ids["ok"]], got[ids["bad"]]
    assert done["ended"] is not None and done["started"] is not None and done["ended"] > done["started"]
    assert bad["ended"] is not None and bad["started"] is not None
    assert got[ids["run"]]["started"] is not None and got[ids["run"]]["ended"] is None


def test_the_list_never_carries_result_text(api) -> None:
    client, main = api
    append(main, [calls(1, tu("ok", "Read", file_path="/a")), answer(2, "ok", "SECRET-RESULT-TEXT"),
                  calls(3, tu("bad", "Bash", command="x")), answer(4, "bad", "SECRET-ERROR-TEXT", error=True)])
    raw = client.get(_url("steps"), params={"ids": ",".join(step_ids(client, _url).values())}).text
    assert "SECRET-RESULT-TEXT" not in raw and "SECRET-ERROR-TEXT" not in raw


def test_every_list_state_and_time_equals_the_details(api) -> None:
    client, main = api
    _mixed(main)
    ids = step_ids(client, _url)
    got = _list(client, list(ids.values()))
    for event_id in ids.values():
        detail = _detail(client, event_id)
        assert {k: got[event_id][k] for k in ("state", "started", "ended")} == {k: detail[k] for k in ("state", "started", "ended")}


def test_a_result_found_later_wins_in_the_list_too(api) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), fold_user(3, "next prompt"), answer(9, "s1", "real")])
    assert _list(client, [step_ids(client, _url)["s1"]]).popitem()[1]["state"] == "done"


def test_a_sidechain_line_in_the_main_file_does_not_end_a_running_call(api) -> None:
    client, main = api
    side = lambda record: {**record, "isSidechain": True}  # noqa: E731
    append(main, [calls(1, tu("s1", "Bash", command="sleep")), side(fold_user(2, "sub prompt")), side(assistant(3, [{"type": "text", "text": "x"}], msg="m9"))])
    assert _list(client, [step_ids(client, _url)["s1"]]).popitem()[1]["state"] == "running"


def test_a_subagents_own_file_counts_its_sidechain_lines_so_its_interrupted_call_is_interrupted(api) -> None:
    client, main = api
    aid = "a1b2c3d4e5f60718a"
    append(main, [fold_user(0, "go"), calls(1, tu("A1", "Agent", description="d", prompt="p")), answer(2, "A1", "x", agentId=aid)])
    side = lambda record: {**record, "isSidechain": True, "agentId": aid}  # noqa: E731
    append(main.parent / CONV / "subagents" / f"agent-{aid}.jsonl",
           [side(fold_user(0, "p")), side(calls(1, tu("s1", "Bash", command="sleep"))), side(esc(3, tool=True)), side(fold_user(5, "next"))])
    page = client.get(_url("events"), params={"thread": f"agent:{aid}", "level": 3}).json()
    event_id = next(e["id"] for e in page["events"] if e["kind"] == "tool_call" and e["data"]["tool_use_id"] == "s1")
    assert _list(client, [event_id]).popitem()[1]["state"] == "interrupted"


def test_the_bound_answers_unknown_for_a_call_whose_result_lies_past_it_and_not_for_a_near_one(api, monkeypatch) -> None:
    client, main = api
    pad = "p" * 600
    append(main, [calls(1, tu("far", "Bash", command="a")), *[fold_user(2, pad) for _ in range(6)], answer(9, "far", "late"),
                  calls(10, tu("near", "Bash", command="b")), answer(11, "near", "ok")])
    ids = step_ids(client, _url)
    monkeypatch.setattr(step_scan, "MAX_FORWARD_BYTES", 1500)
    got = _list(client, [ids["far"], ids["near"]])
    assert got[ids["far"]]["state"] == "unknown" and got[ids["near"]]["state"] == "done"
    assert _detail(client, ids["far"])["state"] == "unknown"


def test_one_forward_pass_settles_every_id_of_a_file(api, monkeypatch) -> None:
    client, main = api
    _mixed(main)
    ids = step_ids(client, _url)
    passes: List[int] = []
    real = step_scan.forward_results
    monkeypatch.setattr(step_scan, "forward_results", lambda path, wants, *a, **k: passes.append(len(wants)) or real(path, wants, *a, **k))
    singles: List[str] = []
    monkeypatch.setattr(step_scan, "forward_result", lambda *a, **k: singles.append("x"))
    _list(client, list(ids.values()))
    assert passes == [4] and singles == []


def test_a_running_call_turns_done_on_the_next_read(api) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep"))])
    event_id = step_ids(client, _url)["s1"]
    assert _list(client, [event_id])[event_id]["state"] == "running"
    append(main, [answer(4, "s1", "out")])
    after = _list(client, [event_id])[event_id]
    assert after["state"] == "done" and after["ended"] is not None
