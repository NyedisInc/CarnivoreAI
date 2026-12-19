
from __future__ import annotations

import json
from typing import Any

import pytest

from src.core.timeline import bodies, step_scan, step_text
from tests.python.timeline.exposure_helpers import CONV, append
from tests.python.timeline.fold_fixtures import assistant, esc
from tests.python.timeline.fold_fixtures import user as fold_user
from tests.python.timeline.steps_support import answer, calls, leaks, make_token, step_ids, tu

TOKEN = make_token()
PLAIN = "Xk29fLq8Zt71mVb4Rw6PcN0sYh3GdJ5e"


def _url(path: str) -> str:
    return f"/api/v1/sessions/ses_1/timeline/{path}"


def _target(client: Any, event_id: str) -> str:
    return client.get(_url("steps"), params={"ids": event_id}).json()["steps"][0].get("target", "")


def _detail(client: Any, event_id: str) -> Any:
    return client.get(_url(f"steps/{event_id}")).json()


def _one_call(api: Any, block: Any, result: Any = "ok") -> Any:
    client, main = api
    append(main, [calls(1, block), answer(2, block["id"], result)])
    return client, step_ids(client, _url)[block["id"]]



def test_defect1_a_recipient_cut_at_60_characters_never_shows_half_a_token(api) -> None:
    client, event_id = _one_call(api, tu("m1", "SendMessage", to=["p" * 36 + TOKEN], message="m"))
    assert not leaks(_target(client, event_id), TOKEN)


@pytest.mark.parametrize("sep", ["\n", "\x0c", "\x1c", "\r\n"])
def test_defect1_a_command_split_inside_the_token_by_a_line_break_shows_no_half(api, sep: str) -> None:
    client, event_id = _one_call(api, tu("b1", "Bash", command="echo " + TOKEN[:20] + sep + TOKEN[20:]))
    assert not leaks(_target(client, event_id), TOKEN)
    assert not leaks(_detail(client, event_id)["target"], TOKEN)


def test_defect1_a_file_name_that_is_the_tail_of_a_webhook_url_is_starred(api) -> None:
    path = "/x/https:/hooks.slack.com/services/T0/B0/" + PLAIN[:24]
    client, event_id = _one_call(api, tu("r1", "Read", file_path=path))
    assert not leaks(_target(client, event_id), PLAIN[:24])



def test_defect2_a_long_telling_field_name_still_stars_its_value(api) -> None:
    name = "integration_settings_production_environment_stripe_webhook_signing_secret"
    client, event_id = _one_call(api, tu("k1", "mcp__s__do", **{name: PLAIN}))
    assert not leaks(_detail(client, event_id), PLAIN)


def test_defect2_a_secret_inside_a_field_name_crossing_character_60_is_starred(api) -> None:
    client, event_id = _one_call(api, tu("k2", "mcp__s__do", **{"a" * 44 + TOKEN: "v"}))
    assert not leaks(_detail(client, event_id), TOKEN)



def _state_cases() -> Any:
    meta = lambda text: fold_user(3, [{"type": "text", "text": text}], isMeta=True)  # noqa: E731
    return {
        "skill text line": [assistant(2, [tu("s2", "Skill", skill="x")], msg="m1"), answer(2, "s2"), meta("Base directory for this skill")],
        "image note": [assistant(2, [tu("s2", "Read", file_path="/a.png")], msg="m1"), answer(2, "s2"), meta("[Image: original 10x10]")],
        "local command": [fold_user(3, "<command-name>/usage</command-name>")],
        "local stdout": [fold_user(3, "<local-command-stdout>x</local-command-stdout>")],
        "another assistant message": [assistant(3, [{"type": "text", "text": "hi"}], msg="m2")],
        "a new prompt": [fold_user(3, "next prompt")],
    }


@pytest.mark.parametrize("case", list(_state_cases()))
def test_defect3_a_result_found_later_wins_over_a_line_that_looked_like_moving_on(api, case: str) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), *_state_cases()[case], answer(9, "s1", "real output")])
    got = _detail(client, step_ids(client, _url)["s1"])
    assert got["state"] == "done" and got["result"]["text"] == "real output"


@pytest.mark.parametrize("case", ["skill text line", "image note", "local command", "local stdout"])
def test_defect3_meta_and_local_command_lines_do_not_make_a_running_call_interrupted(api, case: str) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), *_state_cases()[case]])
    assert _detail(client, step_ids(client, _url)["s1"])["state"] == "running"


def test_defect3_a_real_interruption_is_still_interrupted_and_the_limit_is_unknown(api, monkeypatch) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), esc(3, tool=True), fold_user(5, "next")])
    ids = step_ids(client, _url)
    assert _detail(client, ids["s1"])["state"] == "interrupted"
    monkeypatch.setattr(step_scan, "MAX_FORWARD_BYTES", 10)
    assert _detail(client, ids["s1"])["state"] == "unknown"



def _sub_file(main: Any, aid: str) -> Any:
    return main.parent / CONV / "subagents" / f"agent-{aid}.jsonl"


def test_defect4_a_subagent_transcript_call_that_was_interrupted_reads_interrupted(api) -> None:
    client, main = api
    aid = "a1b2c3d4e5f60718a"
    append(main, [fold_user(0, "go"), calls(1, tu("A1", "Agent", description="d", prompt="p")), answer(2, "A1", "x", agentId=aid)])
    side = lambda record: {**record, "isSidechain": True, "agentId": aid}  # noqa: E731
    append(_sub_file(main, aid), [side(fold_user(0, "p")), side(calls(1, tu("s1", "Bash", command="sleep"))), side(esc(3, tool=True)), side(fold_user(5, "next"))])
    page = client.get(_url("events"), params={"thread": f"agent:{aid}", "level": 3}).json()
    event_id = next(e["id"] for e in page["events"] if e["kind"] == "tool_call" and e["data"]["tool_use_id"] == "s1")
    assert _detail(client, event_id)["state"] == "interrupted"


def test_defect4_sidechain_lines_in_a_main_transcript_do_not_end_a_running_call(api) -> None:
    client, main = api
    side = lambda record: {**record, "isSidechain": True}  # noqa: E731
    append(main, [calls(1, tu("s1", "Bash", command="sleep")), side(fold_user(2, "sub prompt")), side(assistant(3, [{"type": "text", "text": "sub"}], msg="m9")), side(esc(4))])
    assert _detail(client, step_ids(client, _url)["s1"])["state"] == "running"



HALF = "Xk29fLq8\ud83dZt71mVb4Rw6"


def _surrogate_cases() -> Any:
    return {
        "command": ("Bash", {"command": "PASSWORD=" + HALF + " run"}, "ok", False),
        "result": ("Bash", {"command": "ls"}, "token=" + HALF, False),
        "error": ("Bash", {"command": "ls"}, "token=" + HALF, True),
        "nested": ("mcp__s__do", {"e": {"c": "password=" + HALF}}, "ok", False),
        "toolname": ("mcp__s__password=" + HALF, {"a": 1}, "ok", False),
        "key": ("mcp__s__do", {"password=" + HALF: "v"}, "ok", False),
    }


@pytest.mark.parametrize("case", list(_surrogate_cases()))
def test_defect5_a_lone_surrogate_in_a_starred_value_fails_nothing(api, case: str) -> None:
    client, main = api
    name, tool_input, result, error = _surrogate_cases()[case]
    append(main, [calls(1, {"type": "tool_use", "id": "u1", "name": name, "input": tool_input}), answer(2, "u1", result, error)])
    event_id = step_ids(client, _url)["u1"]
    listed = client.get(_url("steps"), params={"ids": event_id})
    detail = client.get(_url(f"steps/{event_id}"))
    assert listed.status_code == 200 and listed.json()["steps"][0]["available"] is True
    assert detail.status_code == 200 and detail.json()["available"] is True and detail.json()["state"] in ("done", "failed")
    assert "\ud83d" not in json.dumps(detail.json(), ensure_ascii=False)


def test_defect5_the_events_route_survives_a_surrogate_in_a_starred_result(api) -> None:
    client, main = api
    append(main, [calls(1, tu("u1", "Bash", command="ls")), answer(2, "u1", "token=" + HALF)])
    page = client.get(_url("events"), params={"after": f"{CONV}:main:0:", "level": 3, "limit": 50}).json()
    rid = next(e["id"] for e in page["events"] if e["kind"] == "tool_result")
    assert client.get(_url(f"events/{rid}")).status_code == 200



def test_defect6_a_deeply_nested_input_gives_a_truthful_answer_on_both_routes(api) -> None:
    client, main = api
    depth = 2_000
    line = json.dumps(calls(1, tu("d1", "mcp__s__do", x="@@")), separators=(",", ":")).replace('"@@"', '{"a":' * depth + "1" + "}" * depth)
    main.parent.mkdir(parents=True, exist_ok=True)
    with open(main, "ab") as handle:
        handle.write(line.encode() + b"\n")
    append(main, [answer(2, "d1")])
    event_id = step_ids(client, _url)["d1"]
    detail = client.get(_url(f"steps/{event_id}"))
    body = client.get(_url(f"events/{event_id}"))
    assert detail.status_code == 200 and body.status_code == 200
    assert detail.json()["available"] is True and detail.json()["state"] == "done"
    assert bodies.TOO_DEEP_TEXT in json.dumps(detail.json()["input"]) and bodies.TOO_DEEP_TEXT in (body.json().get("body") or "")
    extreme = 20_000
    bad_line = json.dumps(calls(3, tu("d2", "mcp__s__do", x="@@")), separators=(",", ":")).replace('"@@"', '{"a":' * extreme + "1" + "}" * extreme)
    with open(main, "ab") as handle:
        handle.write(bad_line.encode() + b"\n")
    page = client.get(_url("events"), params={"after": f"{CONV}:main:0:", "level": 3, "limit": 500})
    assert page.status_code == 200



def test_defect7_a_token_in_an_mcp_tool_name_is_starred_in_the_target_too(api) -> None:
    client, event_id = _one_call(api, tu("n1", "mcp__x__" + TOKEN, a=1))
    listed = client.get(_url("steps"), params={"ids": event_id}).json()["steps"][0]
    assert not leaks(listed, TOKEN)


def test_defect7_two_field_names_equal_after_the_cut_both_stay_visible(api) -> None:
    pre = "x" * 60
    client, event_id = _one_call(api, tu("k1", "mcp__s__do", **{pre + "a": "one", pre + "b": "two"}))
    got = _detail(client, event_id)
    assert sorted(got["input"].values()) == ["one", "two"]


def test_defect7_two_field_names_equal_after_starring_both_stay_visible(api) -> None:
    client, event_id = _one_call(api, tu("k2", "mcp__s__do", **{TOKEN: "one", TOKEN[:-1] + "Q": "two"}))
    got = _detail(client, event_id)
    assert sorted(got["input"].values()) == ["one", "two"]


@pytest.mark.parametrize("tool_input,expected", [
    ({"to": [], "recipient": "bob", "message": "m"}, "bob"),
    ({"to": [{"name": "alice"}], "message": "m"}, "alice"),
    ({"to": [{"name": "alice"}, {"id": "bob"}, {"name": "carol"}, {"name": "dave"}], "message": "m"}, "alice, bob, carol +1 more"),
])
def test_defect7_a_recipient_list_that_is_empty_or_of_objects_still_names_a_peer(api, tool_input: Any, expected: str) -> None:
    client, event_id = _one_call(api, tu("m1", "SendMessage", **tool_input))
    assert _target(client, event_id) == expected


def test_defect7_a_command_whose_first_line_is_only_color_codes_uses_the_next_line(api) -> None:
    client, event_id = _one_call(api, tu("b1", "Bash", command="\x1b[0m\nls -la"))
    assert _target(client, event_id) == "ls -la"


def test_defect7_the_hold_back_at_the_window_end_keeps_a_cut_credential_out(monkeypatch) -> None:
    monkeypatch.setattr(bodies, "MAX_WINDOW_BYTES", 300)
    shown, cut = step_text.clean("x" * 270 + TOKEN + "y" * 2000)
    assert cut is True and shown == "" and not leaks(shown, TOKEN, 5)
