
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

from src.core.subagents.reader import subagents_dir_for
from src.core.timeline import agent_meta, files
from tests.python.timeline.exposure_helpers import CONV, append
from tests.python.timeline.fold_fixtures import assistant, turn_end, user
from tests.python.timeline.test_agent_chat import _agent_file, _url

WIDE = 600 * 1024


def _read_all_older(client: Any, thread: str) -> List[str]:
    page = client.get(_url("events"), params={"thread": thread, "from_end": True, "level": 3}).json()
    seen = [e["id"] for e in page["events"]]
    older, hops = page["older"], 0
    while older:
        got = client.get(_url("events"), params={"thread": thread, "before": older, "level": 3}).json()
        assert got["events"], "an older page must not be empty while a cursor stands"
        seen = [e["id"] for e in got["events"]] + seen
        older, hops = got["older"], hops + 1
        assert hops < 60
    return seen


def _forward_all(client: Any, thread: str) -> List[str]:
    got = client.get(_url("events"), params={"thread": thread, "level": 3, "limit": 500}).json()
    ids = [e["id"] for e in got["events"]]
    for _ in range(60):
        more = client.get(_url("events"), params={"after": got["next"], "level": 3, "limit": 500}).json()
        if not more["events"]:
            break
        ids += [e["id"] for e in more["events"]]
        got = more
    return ids


def _small_turns(start: int, count: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(count):
        out += [user(start + i * 2, f"prompt {start + i} " + "y" * 800), assistant(start + i * 2 + 1, [{"type": "text", "text": f"reply {start + i}"}], msg=f"s{start + i}", stop="end_turn")]
    return out


def test_a_wide_line_in_the_middle_does_not_hide_the_prompt_or_history(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    wide = assistant(500, [{"type": "text", "text": "w" * WIDE}], msg="wide", stop="end_turn")
    _agent_file(main, "wm", [user(1, "the first prompt")] + _small_turns(10, 40) + [wide] + _small_turns(600, 400))
    seen = _read_all_older(client, "agent:wm")
    assert seen == _forward_all(client, "agent:wm")


def test_a_wide_line_as_the_newest_line_gives_a_view_that_opens_at_its_start(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    wide = assistant(500, [{"type": "text", "text": "w" * WIDE}], msg="widelast", stop="end_turn")
    _agent_file(main, "wl", [user(1, "the first prompt")] + _small_turns(10, 150) + [wide])
    page = client.get(_url("events"), params={"thread": "agent:wl", "from_end": True, "level": 3}).json()
    assert page["events"], "a newest line wider than the window is not an empty view"
    assert page["older"] is not None
    seen = _read_all_older(client, "agent:wl")
    assert seen == _forward_all(client, "agent:wl")


def test_a_window_with_more_than_the_page_cap_of_events_reads_to_its_end(api) -> None:
    client, main = api
    append(main, [user(0, "go")])
    path = _agent_file(main, "many", [user(i, f"p{i}") for i in range(1300)])
    page = client.get(_url("events"), params={"thread": "agent:many", "from_end": True, "level": 3}).json()
    assert len(page["events"]) == 1300 and page["older"] is None
    assert page["next"].split(":")[2] == str(path.stat().st_size)
    assert client.get(_url("events"), params={"after": page["next"], "level": 3}).json()["events"] == []


def test_a_symlinked_workflows_folder_is_not_followed(api, tmp_path: Path) -> None:
    client, main = api
    append(main, [user(0, "go")])
    elsewhere = tmp_path / "elsewhere"
    append(elsewhere / "wf_x" / "agent-evil.jsonl", [user(1, "not ours")])
    sub = subagents_dir_for(main)
    sub.mkdir(parents=True, exist_ok=True)
    (sub / "workflows").symlink_to(elsewhere, target_is_directory=True)
    assert files.agent_files(str(main)) == {}


def test_a_symlinked_agent_file_in_a_run_folder_is_skipped(api, tmp_path: Path) -> None:
    client, main = api
    append(main, [user(0, "go")])
    outside = tmp_path / "outside.jsonl"
    append(outside, [user(1, "not ours")])
    run = subagents_dir_for(main) / "workflows" / "wf_ok"
    run.mkdir(parents=True)
    os.symlink(outside, run / "agent-evil.jsonl")
    append(run / "agent-fine.jsonl", [user(2, "ours")])
    assert set(files.agent_files(str(main))) == {"fine"}


def test_a_symlinked_meta_file_is_not_read(api, tmp_path: Path) -> None:
    client, main = api
    append(main, [user(0, "go")])
    agent_meta.forget()
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps({"toolUseId": "call_x"}))
    path = _agent_file(main, "linked", [user(1, "x")])
    os.symlink(secret, agent_meta.meta_path(str(path)))
    assert agent_meta.agent_id_for_call({"linked": str(path)}, "call_x") is None


def test_the_meta_index_reads_each_meta_once_for_many_lookups(api, monkeypatch) -> None:
    client, main = api
    append(main, [user(0, "go")])
    agent_meta.forget()
    for i in range(40):
        _agent_file(main, f"a{i:02d}", [user(i, "x")], meta={"toolUseId": f"call_{i}"})
    listing = files.agent_files(str(main))
    reads: List[str] = []
    real = agent_meta._read_tool_use_id
    monkeypatch.setattr(agent_meta, "_read_tool_use_id", lambda path: (reads.append(path), real(path))[1])
    for i in range(40):
        assert agent_meta.agent_id_for_call(listing, f"call_{i}") == f"a{i:02d}"
    assert len(reads) == 40
    scans: List[int] = []
    monkeypatch.setattr(agent_meta, "_resolve", lambda f: (scans.append(1), (None, True))[1])
    for i in range(40):
        agent_meta.agent_id_for_call(listing, f"call_{i}")
    assert scans == []


def test_a_meta_naming_the_agent_by_an_unsafe_id_is_ignored(api) -> None:
    client, main = api
    agent_meta.forget()
    append(main, [user(0, "go")])
    path = _agent_file(main, "ok", [user(1, "x")], meta={"toolUseId": "call_y"})
    assert agent_meta.agent_id_for_call({"../evil": str(path)}, "call_y") is None
