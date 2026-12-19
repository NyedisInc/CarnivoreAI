
from __future__ import annotations

import json
from typing import Any, Dict

from src.core.bookmarks.errors import TranscriptUnavailable
from tests.python.timeline.exposure_helpers import CONV, append, user
from tests.python.timeline.steps_support import SECRET, answer, calls, kinds_fixture, result_ids, step_ids, tu


def _url(path: str) -> str:
    return f"/api/v1/sessions/ses_1/timeline/{path}"


def _list(client: Any, ids: Any, **params: Any) -> Dict[str, Any]:
    return client.get(_url("steps"), params={"ids": ",".join(ids), **params}).json()


def test_every_kind_gets_a_kind_and_a_short_target(api) -> None:
    client, main = api
    append(main, kinds_fixture())
    ids = step_ids(client, _url)
    got = {s["id"]: s for s in _list(client, ids.values())["steps"]}
    by_call = {call_id: got[event_id] for call_id, event_id in ids.items()}
    expected = {"r1": ("read", "app.py"), "e1": ("edit", "app.py"), "w1": ("write", "README.md"), "b1": ("command", "ls -la"),
                "s1": ("search", "def main"), "u1": ("web", "example.com/docs/page"), "a1": ("agent", "check the tests"),
                "t1": ("task", "item 42"), "m1": ("message", "orchestrator"), "q1": ("question", "which way?"), "k1": ("skill", "sme"),
                "o1": ("other", "carnivore: session events list")}
    assert {k: (v["kind"], v["target"]) for k, v in by_call.items()} == expected
    assert all(v["available"] is True for v in by_call.values())


def test_the_target_can_be_relative_to_the_working_dir(api, tmp_path) -> None:
    client, main = api
    work = str(tmp_path)
    append(main, [calls(1, tu("r1", "Read", file_path=f"{work}/src/deep/app.py")), answer(2, "r1")])
    event_id = step_ids(client, _url)["r1"]
    assert _list(client, [event_id])["steps"][0]["target"] == "app.py"
    assert _list(client, [event_id], relative="true")["steps"][0]["target"] == "src/deep/app.py"


def test_parallel_calls_each_get_their_own_result_in_any_order(api) -> None:
    client, main = api
    append(main, [calls(1, tu("p1", "Bash", command="one"), tu("p2", "Bash", command="two")), answer(2, "p2", "result two"), answer(3, "p1", "result one")])
    ids = step_ids(client, _url)
    one, two = (client.get(_url(f"steps/{ids[c]}")).json() for c in ("p1", "p2"))
    assert one["result"]["text"] == "result one" and two["result"]["text"] == "result two"
    assert one["input"]["command"] == "one" and two["input"]["command"] == "two"
    assert one["state"] == two["state"] == "done" and one["ended"] and one["started"]


def test_a_failed_step_carries_the_error_text(api) -> None:
    client, main = api
    append(main, [calls(1, tu("f1", "Edit", file_path="/a/b.py", old_string="x", new_string="y")), answer(2, "f1", "String to replace not found", error=True)])
    got = client.get(_url(f"steps/{step_ids(client, _url)['f1']}")).json()
    assert got["failed"] is True and got["state"] == "failed" and got["error"]["text"] == "String to replace not found" and got["result"] is None
    assert got["input"] == {"file_path": "/a/b.py", "old_string": "x", "new_string": "y"}


def test_a_step_with_no_result_yet_is_running(api) -> None:
    client, main = api
    append(main, [calls(1, tu("g1", "Bash", command="sleep 100"))])
    got = client.get(_url(f"steps/{step_ids(client, _url)['g1']}")).json()
    assert got["state"] == "running" and got["failed"] is False and got["result"] is None and got["ended"] is None
    append(main, [answer(5, "g1", "done now")])
    assert client.get(_url(f"steps/{step_ids(client, _url)['g1']}")).json()["result"]["text"] == "done now"


def test_a_huge_result_and_a_huge_input_are_cut_with_their_total_size(api) -> None:
    client, main = api
    big = "line of output\n" * 40000
    append(main, [calls(1, tu("h1", "Write", file_path="/a/b.txt", content=big)), answer(2, "h1", [{"type": "text", "text": big}])])
    got = client.get(_url(f"steps/{step_ids(client, _url)['h1']}")).json()
    assert got["result"]["truncated"] is True and len(got["result"]["text"]) <= 8192 and got["result"]["chars"] == len(big)
    assert got["input_truncated"] is True and sum(len(v) for v in got["input"].values()) <= 8192 + 200 and got["input_chars"] >= len(big)


def test_a_secret_in_a_command_is_starred_in_target_input_and_result(api) -> None:
    client, main = api
    append(main, [calls(1, tu("x1", "Bash", command=f"export TOKEN={SECRET} && deploy")), answer(2, "x1", f"using {SECRET}")])
    event_id = step_ids(client, _url)["x1"]
    listed = _list(client, [event_id])
    got = client.get(_url(f"steps/{event_id}")).json()
    assert SECRET not in json.dumps(listed) and SECRET not in json.dumps(got) and "deploy" in got["input"]["command"]


def test_an_id_from_another_session_is_never_read(api) -> None:
    client, main = api
    append(main, [calls(1, tu("c1", "Bash", command="ls")), answer(2, "c1")])
    own = step_ids(client, _url)["c1"]
    foreign = own.replace(CONV, "f0000000-0000-4000-9000-000000000000", 1)
    item = _list(client, [foreign, own])["steps"]
    assert item[0] == {"id": foreign, "available": False, "reason": "other_session"} and item[1]["available"] is True
    assert client.get(_url(f"steps/{foreign}")).status_code == 404


def test_malformed_lines_in_the_file_and_malformed_ids_do_not_break_a_read(api) -> None:
    client, main = api
    append(main, [calls(1, tu("m1", "Bash", command="ls"))])
    with open(main, "ab") as handle:
        handle.write(b"{not json at all\n\xff\xfe\n\n")
    append(main, [answer(3, "m1", "fine")])
    event_id = step_ids(client, _url)["m1"]
    assert client.get(_url(f"steps/{event_id}")).json()["result"]["text"] == "fine"
    steps = _list(client, ["nonsense", event_id, "a:b:1:0"])["steps"]
    assert [s["available"] for s in steps] == [False, True, False] and steps[0]["reason"] == "bad_id"
    assert client.get(_url("steps/nonsense")).status_code == 422


def test_a_stale_id_and_an_event_that_is_not_a_step_say_so(api) -> None:
    client, main = api
    append(main, [user(0, "go"), calls(1, tu("s1", "Bash", command="ls")), answer(2, "s1")])
    ids = step_ids(client, _url)
    stale = ids["s1"][:-8] + "00000000"
    assert client.get(_url(f"steps/{stale}")).json() == {"session_uuid": client.get(_url("state")).json()["session_uuid"], "id": stale, "available": False, "reason": "stale"}
    page = client.get(_url("events"), params={"after": f"{CONV}:main:0:"}).json()["events"]
    talk = [e["id"] for e in page if e["kind"] in ("prompt", "reply")]
    assert talk and all(s["reason"] == "not_a_step" for s in _list(client, talk)["steps"])


def test_a_missing_transcript_is_a_plain_not_available_never_a_500(api, monkeypatch) -> None:
    from src.core.timeline import files

    client, main = api
    append(main, [calls(1, tu("n1", "Bash", command="ls")), answer(2, "n1")])
    event_id = step_ids(client, _url)["n1"]

    def gone(conv: str, cwd: Any) -> str:
        raise TranscriptUnavailable("gone")

    monkeypatch.setattr(files, "main_file", gone)
    detail = client.get(_url(f"steps/{event_id}"))
    assert detail.status_code == 200 and detail.json()["available"] is False and detail.json()["reason"] == "transcript_unavailable"
    listed = client.get(_url("steps"), params={"ids": event_id})
    assert listed.status_code == 200 and listed.json()["steps"][0] == {"id": event_id, "available": False, "reason": "transcript_unavailable"}


def test_the_list_is_bounded_and_the_feature_switch_is_asked_first(api, switch) -> None:
    client, main = api
    append(main, [calls(1, tu("l1", "Bash", command="ls"))])
    many = ",".join(f"{CONV}:main:{n}:0:aaaaaaaa" for n in range(101))
    assert client.get(_url("steps"), params={"ids": many}).status_code == 422
    assert client.get(_url("steps"), params={"ids": ""}).status_code == 422
    switch.on = False
    assert client.get(_url("steps"), params={"ids": "a"}).status_code == 409
    assert client.get(_url("steps/a")).status_code == 409


def test_a_result_event_id_opens_the_same_step(api) -> None:
    client, main = api
    append(main, [calls(1, tu("d1", "Bash", command="make test")), answer(2, "d1", "all green")])
    got = client.get(_url(f"steps/{result_ids(client, _url)['d1']}")).json()
    assert got["kind"] == "command" and got["input"]["command"] == "make test" and got["result"]["text"] == "all green"


def test_a_sub_agent_step_names_its_agent_and_the_thread_when_its_file_exists(api) -> None:
    client, main = api
    sub = main.parent / CONV / "subagents" / "agent-ab12.jsonl"
    append(sub, [calls(1, tu("z1", "Bash", command="ls"))])
    append(main, [calls(1, tu("g1", "Agent", description="look around", subagent_type="Explore", prompt="p")), answer(2, "g1", "agent done", agentId="ab12"),
                  calls(3, tu("g2", "Agent", description="gone", subagent_type="Explore", prompt="p")), answer(4, "g2", "x", agentId="ff99")])
    ids = step_ids(client, _url)
    first = client.get(_url(f"steps/{ids['g1']}")).json()
    second = client.get(_url(f"steps/{ids['g2']}")).json()
    assert first["agent"] == {"id": "ab12", "thread": "agent:ab12"} and second["agent"] == {"id": "ff99", "thread": None}
    assert first["input"]["description"] == "look around"
