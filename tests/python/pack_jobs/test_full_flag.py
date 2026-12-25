
from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.agy import install as agy_install
from src.core.beast_prompts import launch_hooks
from src.core.mcp import instructions, pack_jobs_tools
from src.core.pack.jobs import engine_agent, full_flag, launch_line, load_store, locality, place, policy, precheck_hook, precheck_learn
from src.core.pack.jobs.host import _replace_roots
from src.core.pack.jobs.ssh import view as ssh_view
from src.core.pack.jobs.ssh.readings import Link, Readings
from src.core.pack.jobs.store import JobStore
from src.core.pack.jobs.types import CAP_JOBS, JobError
from src.core.pack.machines import runtime as machines_runtime
from src.core.pack.placement import explain, maintain
from src.core.pack.reserve.holds import HOLDS
from tests.python.pack.jobs.test_pack_load_balance import UID, _mi, _snap
from tests.python.pack.jobs.test_pack_ssh_placement import FP, KEY, Clock, StubConn, pressure_lines, probe_lines

HEAVY = ("cd web && npm run build", "venv/bin/python3 -m pytest -q", "/Applications/Blender.app/Contents/MacOS/Blender -b x", "node scripts/build-all.mjs",
         "timeout 300 ./run.sh", "PY=pytest; $PY -q", "echo a\nmake")
SPACED = "/Users/a/My Projects/app"
ESCAPED = SPACED.replace(" ", "\\ ")
LIGHT = ("git status", "python3 x.py", "bash notes.sh", "npm install", "ls | head", "curl https://example.com")


class _Engine:

    def __init__(self, folder: Path) -> None:
        self.store, self._db, self.view = JobStore(folder), folder / "app.db", None
        with sqlite3.connect(self._db) as conn:
            conn.execute("CREATE TABLE projects (uid TEXT, root TEXT, host_key TEXT, archived_at REAL)")
            conn.execute("INSERT INTO projects VALUES (?, '/w', 'local', NULL)", (UID,))
        policy.set_auto(self.store, UID, True)

    def _open_db(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db)

    def _view_for(self, root: str, uid: str, *, far: bool = True) -> place.PlaceView:
        return self.view

    def _agent_view(self, view, *, family=None):
        return view

    def _setup_needs(self, *args):
        raise AssertionError("setup needs read on the beat")


def _pack(mine: float, theirs: float, peer: str = "id-b") -> place.PlaceView:

    def hold(*_args) -> None:
        raise AssertionError("a check took room")

    me, other = _snap("id-a", "host-a", busy_15s=mine, busy_1m=mine), _snap(peer, "host-b", busy_15s=theirs, busy_1m=theirs)
    return place.PlaceView(self_input=_mi("id-a", "host-a", me, is_self=True), peers=[_mi(peer, "host-b", other)],
                           caps={"id-a": [CAP_JOBS], peer: [CAP_JOBS]}, master_id="id-a", ssh_hold=hold)


def test_the_flag_follows_placement_and_never_outlives_a_reason_for_it(monkeypatch, tmp_path):
    eng, target = _Engine(tmp_path), tmp_path / "state" / full_flag.NAME
    monkeypatch.setattr(full_flag.boot, "engine", lambda: eng)
    flag, held = full_flag.FullFlag(target), HOLDS.total()
    for mine, theirs, up in ((9.5, 0.5, True), (9.5, 9.5, False), (9.5, 0.5, True), (0.5, 9.5, False)):
        eng.view = _pack(mine, theirs)
        flag.tick()
        assert target.exists() is up, (mine, theirs)
        if up:
            assert stat.S_IMODE(target.stat().st_mode) == 0o600 and target.read_text().splitlines() == list(precheck_hook.FLAG_PATTERNS)
    eng.view = _pack(9.5, 0.5, peer="ssh:box")
    flag.tick()
    assert target.exists() and HOLDS.total() == held
    policy.set_auto(eng.store, UID, False)
    flag.tick()
    assert not target.exists()
    for broken in (JobError("jobs_not_ready", "x", 503), RuntimeError("x")):
        target.write_text("left behind by an app that died\n")

        def fail(error=broken):
            raise error

        monkeypatch.setattr(full_flag.boot, "engine", fail)
        flag.tick()
        assert not target.exists()


def test_the_beat_never_calls_an_ssh_computer_and_an_unknown_one_raises_the_flag_only_when_this_one_is_full(monkeypatch, tmp_path):
    eng, target, clock = _Engine(tmp_path), tmp_path / "state" / full_flag.NAME, Clock(time.time())
    eng._view_for, eng._agent_view = place.live_view, engine_agent.AgentMixin._agent_view
    far = StubConn(probe_lines(), pressure_lines())
    readings, flag, mine = Readings(eng.store, lambda key: Link("box", far), clock), full_flag.FullFlag(target), []
    me = SimpleNamespace(install_id="id-a", label="host-a", roster=None, content_alpha=lambda: "id-a",
                         own_snapshot=lambda: _snap("id-a", "host-a", busy_15s=mine[-1], busy_1m=mine[-1]))
    monkeypatch.setattr("time.time", clock)
    monkeypatch.setattr(full_flag.boot, "engine", lambda: eng)
    monkeypatch.setattr(ssh_view, "shared", lambda _store: readings)
    monkeypatch.setattr(machines_runtime, "wiring", lambda: SimpleNamespace(runtime=me, open_db=eng._open_db, peers=lambda: []))
    monkeypatch.setattr(explain, "lookup_project", lambda *_a: explain.Presence(UID, "id-a", None))
    eng.store.ssh_target_put(KEY, takes_work=1, pinned_fp=FP)

    async def beats(busy: float, count: int = 1) -> bool:
        readings.bind()
        mine.append(busy)
        far.calls.clear()
        for _ in range(count):
            clock.now += 10.0
            await asyncio.to_thread(flag.tick)
        assert far.calls == [], "the beat called an ssh computer"
        return target.exists()

    async def life() -> None:
        assert not await beats(0.5, 12)
        assert await beats(9.5, 12)
        await readings.for_placement()
        assert await beats(9.5) and await beats(0.5)
        assert not await beats(0.5, 2)
        far.answers["pressure"] = pressure_lines(load="90 90 90 1/200 99")
        await readings.for_placement()
        assert not await beats(9.5, 2)
        assert await beats(9.5, 2)
        far.silent = True
        await readings.for_placement()
        assert not await beats(9.5, 11)
        assert await beats(9.5, 2)
        policy.set_lists(eng.store, UID, never_use=["ssh:" + KEY])
        assert not await beats(9.5)
        policy.set_lists(eng.store, UID, never_use=[])
        assert await beats(9.5)
        eng.store.ssh_target_put(KEY, takes_work=0)
        assert not await beats(9.5)

    asyncio.run(life())


def test_the_maintenance_beat_keeps_the_flag_and_takes_it_away_at_start_and_stop(monkeypatch):
    seen, real_run = [], maintain.run

    class Stop(BaseException):
        pass

    def open_db():
        raise Stop

    async def one_beat(*args, **kwargs):
        with pytest.raises(Stop):
            await real_run(*args, **{**kwargs, "tick": 0, "extra": (), "gauge": None, "metrics_beat": None, "zombie": None})

    async def life():
        await maintain.start(SimpleNamespace(state=None), wired)
        await asyncio.sleep(0)

    wired = SimpleNamespace(open_db=open_db, runtime=SimpleNamespace(collector=SimpleNamespace(add_extra=lambda *_a: None)))
    idle = SimpleNamespace(boot_clear=lambda: None, tick=lambda covered: None, parked_cores=0.0, held_pids=frozenset)
    monkeypatch.setattr(maintain.throttle_mod, "Throttle", lambda **_k: idle)
    monkeypatch.setattr(maintain.session_demote, "build", lambda _w: idle)
    monkeypatch.setattr(maintain.full_flag, "FullFlag", lambda: SimpleNamespace(clear=lambda: seen.append("clear"), tick=lambda: seen.append("tick")))
    monkeypatch.setattr(maintain, "run", one_beat)
    asyncio.run(life())
    assert seen == ["clear", "tick", "clear"]


def test_learned_shapes_and_owner_pins_are_lines_of_the_flag(tmp_path):
    store = JobStore(tmp_path)
    for shape, seconds in (("deploy.sh <path>", 90.0), ("quick.sh", 5.0), ("pinned.sh", 90.0)):
        for _ in range(2):
            precheck_learn.record(store, UID, shape, seconds)
    precheck_learn.record(store, "other", "elsewhere.sh", 900.0, cpu_s=900.0)
    load_store.shape_override_set(store, UID, "always.sh -x", "always_offload")
    load_store.shape_override_set(store, UID, "pinned.sh", "local_only")
    assert precheck_learn.heavy_shapes(store, [UID]) == ["always.sh -x", "deploy.sh <path>"]


@pytest.mark.parametrize("shell", [s for s in ("/bin/sh", "/bin/dash", "/bin/bash", "/bin/zsh") if shutil.which(s)])
def test_the_launch_line_starts_python_only_for_a_command_that_may_be_heavy_while_the_flag_is_up(shell, monkeypatch, tmp_path):
    flag, ran, stub = tmp_path / "sta te" / full_flag.NAME, tmp_path / "ran", tmp_path / "py thon"
    flag.parent.mkdir()
    stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$4\" > '{ran}'\ncat >> '{ran}'\n")
    stub.chmod(0o755)
    monkeypatch.setattr(launch_hooks.sys, "executable", str(stub))
    monkeypatch.setattr(full_flag, "path", lambda: flag)
    hooks = launch_hooks._entries(True, False)
    before, agent = (block["hooks"][0]["command"] for block in hooks["PreToolUse"])
    after = hooks["PostToolUse"][0]["hooks"][0]["command"]

    def started(line: str, command: str, output: str = "") -> bool:
        ran.unlink(missing_ok=True)
        call = {"tool_name": "Bash", "tool_input": {"command": command}, **({"tool_response": {"stdout": output}} if output else {}), "tool_use_id": "t"}
        data = json.dumps(call, separators=(",", ":"))
        done = subprocess.run([shell, "-c", line], input=data, capture_output=True, text=True, timeout=20)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
        assert not ran.exists() or ran.read_text() == f"{flag}\n{data}"
        return ran.exists()

    assert not any(started(line, "pytest -q") for line in (before, agent, after))
    flag.write_text("\n".join([*precheck_hook.FLAG_PATTERNS, *precheck_hook.shape_lines("bash deploy.sh <path>")]) + "\n")
    assert started(agent, "anything")
    assert all(started(before, c) for c in (*HEAVY, "bash deploy.sh /a 'b\\n\"c'"))
    assert not any(started(before, c) for c in ("git status", "python3 x.py", "ls | head"))
    assert started(after, "make") and not started(after, "python3 x.py", output="pytest passed, make done")
    assert started(after, "make", output="caf\u00e9 \"tool_response\": x") and "%%" not in before + after
    flag.chmod(0)
    assert started(before, "python3 x.py") or os.geteuid() == 0


def test_every_wanted_command_matches_a_flag_line_and_a_light_one_is_not_wanted():
    learned = ["deploy.sh <path>", "python3 job.py --all", "c++ x.cc"]
    lines = [*precheck_hook.FLAG_PATTERNS, *(line for s in learned for line in precheck_hook.shape_lines(s))]
    calls = [(c, False, None) for c in (*HEAVY, "./deploy.sh /a", "python3 job.py --all", "c++ x.cc")] + [("./x", True, None), ("./x", False, 600000)]
    for command, background, timeout in calls:
        assert precheck_hook.wanted(command, background, timeout, lines), command
        text = json.dumps({"tool_name": "Bash", "tool_input": {"command": command, "timeout": timeout, "run_in_background": background}}, separators=(",", ":"))
        assert any(re.search(line, text, re.I) for line in lines), command
    assert not any(precheck_hook.wanted(c, False, 120000, lines) for c in LIGHT)


def test_the_hook_asks_only_about_wanted_commands_with_a_flag_and_about_every_other_one_without(monkeypatch, tmp_path, capsys):
    asked, flag = [], tmp_path / full_flag.NAME
    flag.write_text("\n".join(precheck_hook.shape_lines("deploy.sh N")) + "\n")
    monkeypatch.setattr(precheck_hook, "ask", lambda path, payload, wait: asked.append((path, payload.get("command"))) or {"decision": "block", "computer": "tower"})

    def call(command: str, *argv: str, event: str = "PreToolUse") -> bool:
        asked.clear()
        monkeypatch.setattr(precheck_hook.sys, "argv", ["hook", *argv])
        monkeypatch.setattr(precheck_hook.sys, "stdin", io.StringIO(json.dumps(
            {"hook_event_name": event, "tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/w", "tool_use_id": "t"})))
        assert precheck_hook.main() == 0
        assert ("deny" in capsys.readouterr().out) is (bool(asked) and event == "PreToolUse")
        return bool(asked)

    assert call("pytest -q", str(flag)) and call("./deploy.sh 7", str(flag)) and not call("python3 x.py", str(flag))
    assert call("./deploy.sh 7", str(flag), event="PostToolUse") and not call("python3 x.py", str(flag), event="PostToolUse")
    assert call("pytest -q", str(tmp_path / "gone")) and not call("./deploy.sh 7", str(tmp_path / "gone"))
    assert call("python3 x.py") and not call("git status")


def test_only_work_that_may_be_heavy_waits_long_for_the_server(monkeypatch, tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("agy_hook_under_test", agy_install.PLUGIN_SOURCE / "carnivore_precheck_hook.py")
    agy_hook, waits, flag = importlib.util.module_from_spec(spec), [], tmp_path / full_flag.NAME
    spec.loader.exec_module(agy_hook)
    flag.write_text("x\n")

    def silent(_request, timeout):
        waits.append(timeout)
        raise OSError("no answer")

    monkeypatch.setattr("urllib.request.urlopen", silent)
    for name, value in (("HOOK_URL", "http://127.0.0.1:9/api/v1/hooks"), ("HOOK_TOKEN", "t"), ("SESSION_ID", "s")):
        monkeypatch.setenv("CARNIVORE_" + name, value)

    def wait(hook, call: dict, *argv: str) -> list:
        waits.clear()
        monkeypatch.setattr(hook.sys, "argv", ["hook", *argv])
        monkeypatch.setattr(hook.sys, "stdin", io.StringIO(json.dumps(call)))
        assert hook.main() == 0 and "deny" not in capsys.readouterr().out
        return list(waits)

    def bash(command: str, event: str = "PreToolUse") -> dict:
        return {"hook_event_name": event, "tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/w", "tool_use_id": "t"}

    assert wait(precheck_hook, bash("python3 x.py")) == wait(precheck_hook, bash("python3 x.py", "PostToolUse")) == [0.25]
    for argv in ((), (str(flag),)):
        assert wait(precheck_hook, bash("pytest -q"), *argv) == [1.5] and wait(precheck_hook, bash("pytest -q", "PostToolUse"), *argv) == [0.25]
        assert wait(precheck_hook, {"tool_name": "Agent", "tool_input": {"prompt": "x"}, "cwd": "/w"}, *argv) == [1.5]
    for event in ("PreToolUse", "PostToolUse"):
        assert wait(agy_hook, {"hookEventName": event, "toolCall": {"id": "c", "name": "run_command", "args": {"CommandLine": "python3 x.py"}}}) == [0.25]


@pytest.mark.parametrize("command, inside", [
    (f'pytest "{SPACED}/tests/x.py"', True), (f"cd '{SPACED}' && pytest", True), (f'X="{SPACED}/a" pytest --out="{SPACED}/b c"', True),
    (f"bash -c \"cd '{SPACED}/web' && npm run build\"", True), (f"python3 - <<'EOF'\nopen('{SPACED}/x')\nEOF\npytest", True),
    ("cd '/Users/a/My Projects/app'x/web && make", False), ('cd "/Users/a/My Projects/app"-old && make', False),
    ('pytest "/Users/a/My Projects/other/x.py"', False), ('pytest "/Users/a/My Projects/app two/x.py"', False), ("pytest '/Users/a/My'", False),
    (f'pytest "{SPACED}/../other/x.py"', False), ('bash -c "cat /Users/bob/x && pytest"', False), (f"bash -c \"'{SPACED}/run.sh' /Users/bob/x\"", False),
    ("python3 -c \"open('/Users/bob/x')\"", False), ("pytest <<EOF\n/Users/bob/x\nEOF", False), (f'pytest "{SPACED}/x" # don\'t\ncat /Users/bob/x', False),
    (f"PATH='{SPACED}/bin':/Users/bob/bin pytest", False),
    ("python3 - <<E\nopen(f\"/Users/bob/{x}\")\nE", False), (f"'{SPACED}'/../other/x.sh && make", False),
    (f"pytest {ESCAPED}/x.py -q", True), (f"cd {ESCAPED} && pytest", True), (f'bash -c "cd {ESCAPED}/web && make"', True), (f"cat {ESCAPED}/my\\ file", True),
    (f"pytest {SPACED}/x.py", False), ("pytest /Users/a/My\\ Projects/other/x.py", False), (f"cd {ESCAPED}\\ two && make", False),
    (f"pytest {ESCAPED}/x.py /Users/bob/x", False), (f"cat {ESCAPED}/../other/x", False), (f"cat {ESCAPED.replace(chr(92), chr(92) * 2)}/x", False),
    (f'cat {ESCAPED}/"x y"', False), (f"cd {ESCAPED}/.. && make", False), (f'cd "{SPACED}/.." && make', False),
])
def test_a_quoted_path_is_judged_whole_and_a_path_in_a_quoted_script_still_counts(command, inside):
    assert (locality.local_only_reason(command, SPACED, SPACED) is None) is inside


def test_the_escaped_folder_reaches_the_running_computer_as_its_own_folder():
    sent = locality.plain_roots(f"cd {ESCAPED} && pytest {ESCAPED}/my\\ file {ESCAPED}\\ two/x", [SPACED])
    assert _replace_roots(sent, [SPACED], "/slot") == f"cd /slot && pytest /slot/my\\ file {ESCAPED}\\ two/x"


@pytest.mark.parametrize("command", ["cd {}&&make", "cat {}|wc", "ls `ls {}`", "make -C {}>log", "make -C {}&"])
def test_an_escaped_folder_right_before_an_operator_is_swapped_too(command):
    text = command.format(ESCAPED)
    assert locality.local_only_reason(text, SPACED, SPACED) is None
    assert _replace_roots(locality.plain_roots(text, [SPACED]), [SPACED], "/slot") == command.format("/slot/")


def test_every_text_that_tells_an_agent_when_to_delegate_says_the_same():
    skill = (Path(instructions.__file__).parents[1] / "skills" / "bundled" / "carnivore" / "SKILL.md").read_text()
    agy = (agy_install.PLUGIN_SOURCE / "rules" / "carnivore.md").read_text()
    long_ones = [pack_jobs_tools.WRITE_TOOLS["delegate"][0], instructions._CODEX_PACK_RULE, skill, agy]
    for text in (*long_ones, launch_line.LAUNCH_LINE, instructions._DELEGATE_RULE):
        assert "before" in text and "a build, test suite, render or browser run" in " ".join(text.split()), text[:60]
        assert "BEFORE ANY" not in text and "long runs" not in text
    for text in long_ones:
        assert "ot for reading, searching, git, file edits, short scripts, or commands that use paths outside the project" in " ".join(text.split())
