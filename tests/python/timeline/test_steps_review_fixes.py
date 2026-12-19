
from __future__ import annotations

import json
from typing import Any

from structlog.testing import capture_logs

from src.core.timeline import step_scan, step_text, steps
from tests.python.timeline.exposure_helpers import append
from tests.python.timeline.fold_fixtures import esc, turn_end, user
from tests.python.timeline.steps_support import SECRET, answer, calls, step_ids, tu

PLAIN = "Xk29fLq8Zt71mVb4Rw6PcN0sYh3GdJ5e"


def _url(path: str) -> str:
    return f"/api/v1/sessions/ses_1/timeline/{path}"


def _list(client: Any, ids: Any, **params: Any) -> Any:
    return client.get(_url("steps"), params={"ids": ",".join(ids), **params})


def _detail(client: Any, event_id: str) -> Any:
    return client.get(_url(f"steps/{event_id}")).json()


def test_finding1_a_value_under_a_telling_field_name_is_starred_like_the_body_route(api) -> None:
    client, main = api
    nested = {"config": {"api_key": PLAIN, "user": "bob"}}
    append(main, [calls(1, tu("k1", "mcp__srv__do", api_key=PLAIN, password=PLAIN, token=PLAIN, secret=PLAIN, client_secret=PLAIN,
                              AWS_SECRET_ACCESS_KEY=PLAIN, nested=nested, user="bob")), answer(2, "k1")])
    event_id = step_ids(client, _url)["k1"]
    detail = _detail(client, event_id)
    body = client.get(_url(f"events/{event_id}")).json()["body"]
    assert PLAIN not in body
    assert PLAIN not in json.dumps(detail) and PLAIN not in json.dumps(_list(client, [event_id]).json())
    assert detail["input"]["user"] == "bob" and "*" in detail["input"]["api_key"]
    assert PLAIN not in detail["input"]["nested"] and "bob" in detail["input"]["nested"]


def test_finding2_a_credential_across_the_window_edge_of_colored_output_is_never_half_shown(api) -> None:
    client, main = api
    text = "a" * 100 + "\x1b[31m" * 4891 + SECRET + " tail"
    append(main, [calls(1, tu("c1", "Bash", command="ls")), answer(2, "c1", text)])
    shown = _detail(client, step_ids(client, _url)["c1"])["result"]["text"]
    assert "ghp_Zy9X8" not in shown and "*" * 44 in shown and shown.startswith("a" * 100)


def test_finding3_one_malformed_url_gives_that_step_no_target_and_never_fails_the_list(api) -> None:
    client, main = api
    append(main, [calls(1, tu("u1", "WebFetch", url="https://[your-domain]/api/v1"), tu("u2", "WebFetch", url="https://h℀.com/x"),
                        tu("u3", "Bash", command="ls")), answer(2, "u1"), answer(3, "u2"), answer(4, "u3")])
    ids = step_ids(client, _url)
    listed = _list(client, [ids["u1"], ids["u2"], ids["u3"]])
    assert listed.status_code == 200
    got = listed.json()["steps"]
    assert [s["available"] for s in got] == [True, True, True] and got[2]["target"] == "ls" and all(isinstance(s["target"], str) for s in got)
    assert client.get(_url(f"steps/{ids['u1']}")).status_code == 200


def test_finding3_any_other_surprise_in_one_steps_data_is_that_steps_reason(api, monkeypatch) -> None:
    client, main = api
    append(main, [calls(1, tu("b1", "Bash", command="boom"), tu("b2", "Bash", command="fine")), answer(2, "b1"), answer(3, "b2")])
    ids = step_ids(client, _url)
    real = steps.target_of

    def shaky(name: str, tool_input: Any, *rest: Any, **more: Any) -> str:
        if isinstance(tool_input, dict) and tool_input.get("command") == "boom":
            raise TypeError("odd data")
        return real(name, tool_input, *rest, **more)

    monkeypatch.setattr(steps, "target_of", shaky)
    with capture_logs() as logs:
        listed = _list(client, [ids["b1"], ids["b2"]])
    got = listed.json()["steps"]
    assert listed.status_code == 200 and got[0]["target"] == "" and got[1]["target"] == "fine"
    assert any(entry["log_level"] == "warning" for entry in logs)


def test_finding4_counts_come_from_the_whole_list(api) -> None:
    client, main = api
    todos = [{"content": f"t{i}", "status": "pending"} for i in range(12)]
    append(main, [calls(1, tu("t1", "TodoWrite", todos=todos), tu("t2", "SendMessage", to=[f"peer{i}" for i in range(12)], message="x")),
                  answer(2, "t1"), answer(3, "t2")])
    ids = step_ids(client, _url)
    got = {s["id"]: s for s in _list(client, [ids["t1"], ids["t2"]]).json()["steps"]}
    assert got[ids["t1"]]["target"] == "12 todos"
    assert got[ids["t2"]]["target"] == "peer0, peer1, peer2 +9 more"


def _state(client: Any, main: Any, records: list) -> str:
    append(main, records)
    return _detail(client, step_ids(client, _url)["s1"])["state"]


def test_finding6_a_call_is_running_only_while_its_turn_is_open_and_it_is_the_newest_work(api) -> None:
    client, main = api
    first = [user(0, "go"), calls(1, tu("s1", "Bash", command="sleep 100"), tu("s2", "Bash", command="ls"))]
    assert _state(client, main, first) == "running"
    assert _state(client, main, [answer(2, "s2", "listing")]) == "running"
    queued = {"type": "attachment", "timestamp": "2026-01-01T00:00:03Z", "attachment": {"type": "queued_command", "prompt": "later"}}
    assert _state(client, main, [queued]) == "running"
    assert _state(client, main, [esc(4, tool=True)]) == "interrupted"


def test_finding6_a_new_prompt_a_turn_end_or_later_work_settles_a_call_with_no_result(api) -> None:
    for records in ([user(5, "next question")], [turn_end(5)],
                    [calls(5, tu("n1", "Bash", command="other"))]):
        client, main = _fresh(api)
        state = _state(client, main, [user(0, "go"), calls(1, tu("s1", "Bash", command="sleep 100")), *records])
        assert state == "interrupted", records


def _fresh(api: Any) -> Any:
    client, main = api
    if main.exists():
        main.write_bytes(b"")
    return client, main


def test_finding6_the_same_assistant_message_going_on_is_still_running(api) -> None:
    client, main = api
    text = {"type": "text", "text": "waiting for it"}
    same = {"type": "assistant", "timestamp": "2026-01-01T00:00:02Z", "message": {"id": "m1", "stop_reason": None, "content": [text]}}
    assert _state(client, main, [user(0, "go"), calls(1, tu("s1", "Bash", command="sleep 100")), same]) == "running"


def test_finding7_a_failed_result_over_the_line_limit_is_unknown_never_success(api, monkeypatch) -> None:
    client, main = api
    monkeypatch.setattr(step_scan, "MAX_RESULT_LINE_BYTES", 4096)
    append(main, [calls(1, tu("o1", "Bash", command="make")), answer(2, "o1", "E" * 20000, error=True)])
    got = _detail(client, step_ids(client, _url)["o1"])
    assert got["state"] == "unknown" and got["failed"] is False and got["ended"] is None
    assert got["result"] == {"text": "", "truncated": True, "chars": None}


def test_finding8_a_deep_nested_input_costs_a_bounded_number_of_redactions_and_repeated_ids_are_read_once(api, monkeypatch) -> None:
    client, main = api
    deep = {f"k{i}": [{"a": f"value {i} {j}", "b": ["x", "y"]} for j in range(8)] for i in range(24)}
    append(main, [calls(1, tu("d1", "mcp__srv__run", **deep)), answer(2, "d1")])
    event_id = step_ids(client, _url)["d1"]
    passes = {"n": 0}
    from src.core import stream_redactor

    real = stream_redactor.redact_whole

    def counted(text: str) -> str:
        passes["n"] += 1
        return real(text)

    monkeypatch.setattr(stream_redactor, "redact_whole", counted)
    got = _list(client, [event_id] * 30).json()["steps"]
    assert len(got) == 30 and all(s == got[0] for s in got)
    assert passes["n"] <= 2


def test_finding9_a_lone_surrogate_is_never_a_500_here_or_on_the_body_route(api) -> None:
    client, main = api
    bad = "ok \ud83d tail"
    append(main, [calls(1, tu("e1", "Bash", command=f"echo {bad}")), answer(2, "e1", bad)])
    event_id = step_ids(client, _url)["e1"]
    assert _list(client, [event_id]).status_code == 200
    detail = client.get(_url(f"steps/{event_id}"))
    assert detail.status_code == 200 and "tail" in detail.json()["result"]["text"]
    assert client.get(_url(f"events/{event_id}")).status_code == 200


def test_finding10_the_tool_name_and_the_field_names_are_redacted_and_capped(api) -> None:
    client, main = api
    append(main, [calls(1, tu("n1", SECRET, **{SECRET: "x", "plain": "y"})), answer(2, "n1")])
    event_id = step_ids(client, _url)["n1"]
    assert SECRET not in json.dumps(_detail(client, event_id)) and SECRET not in json.dumps(_list(client, [event_id]).json())
    assert len(step_text.clean_name("n" * 500)) <= step_text.MAX_NAME_CHARS


def test_finding10_the_shared_names_are_used_and_the_dead_code_is_gone() -> None:
    from dataclasses import fields

    from src.core.timeline import identifiers

    assert steps.AGENT_TOOLS is identifiers.AGENT_TOOLS and steps.AGENT_ID_RE is identifiers.AGENT_ID_RE
    assert "from_result" not in {f.name for f in fields(steps.Call)}


def test_finding10_an_unreadable_transcript_is_logged_with_its_reason(api, monkeypatch) -> None:
    from src.core.timeline import bodies

    client, main = api
    append(main, [calls(1, tu("r1", "Bash", command="ls")), answer(2, "r1")])
    event_id = step_ids(client, _url)["r1"]

    def denied(real: str, ident: Any) -> bytes:
        raise PermissionError(13, "denied")

    monkeypatch.setattr(bodies, "read_line", denied)
    with capture_logs() as logs:
        got = _list(client, [event_id]).json()["steps"][0]
    assert got["reason"] == "transcript_unavailable" and any(e["log_level"] == "warning" and e.get("errno") == 13 for e in logs)
