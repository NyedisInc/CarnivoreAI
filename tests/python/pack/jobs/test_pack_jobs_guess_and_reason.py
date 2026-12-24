
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core.attention import evidence as ev
from src.core.pack.jobs import agent_watch, precheck_learn
from src.core.pack.jobs.agent_host import AgentDeps
from src.core.pack.jobs.types import HostState
from src.core.tmux_transport import run as run_mod
from src.core.tmux_transport.target import exact_pane_target
from test_pack_jobs_agent_host import UNKNOWN, look, run, sim, world  # noqa: E402,F401

HARNESS = ("mkdir -p perf-out; (uname -a; sysctl -n vm.loadavg; timeout 600 venv/bin/python3 scripts/perf/latency_harness.py --budget "
           "--json-out perf-out/latency.json; echo \"exit $?\") > perf-out/run.log 2>&1; tail -40 perf-out/run.log")
SECRET = "sk-" + "ant-api03-" + "q7Rk2Lm9" * 12


@pytest.mark.parametrize("command,shape", [
    (HARNESS, "python3 scripts/perf/latency_harness.py --budget --json-out"),
    ("end=$((SECONDS+280))", None),
    ('n=1; [ "$n" -eq 0 ] || exit 1', None),
    ("trap 'rm -f x' EXIT; kill $pid -0", None),
    ("{ echo a; echo b; } > f", None),
    ('! pgrep -f "src.main"', None),
    ("printf '%s\\n' \"$x\"", None),
    ('if (( SECONDS > 5 )); then echo "exit $?"; fi', None),
    ("uptime; python3 - <<EOF\nprint(1)\nEOF", None),
    ("PY=/x/venv/bin/python3; $PY -I -m pytest -q tests/a.py", "python3 pytest -I -m -q"),
    ("# wait for it\nfor i in 1 2 3; do sleep 1; done; cargo build", "cargo build"),
    ("cat <<'EOF' > f\nrm -rf /\nEOF\nffmpeg -i a.mp4 b.mp4", "ffmpeg a.mpN -i"),
    ("bash -euo pipefail -c 'cd web\n npm run build'", "npm run build"),
    ("env FOO=1 nice -n 10 time timeout 600 cargo build", "cargo build"),
    ("(cd web && npm run build) 2>&1 | tail -5", "npm run build"),
])
def test_shell_syntax_is_not_a_program_and_the_heaviest_one_names_the_shape(command, shape):
    assert precheck_learn.shape(command) == shape


def _prof(shape: str, runs: int, p50: float, longest: float) -> precheck_learn.ShapeProfile:
    return precheck_learn.ShapeProfile(shape, runs, p50, None, None, longest)


@pytest.mark.parametrize("command,prof,kind,cap,guess", [
    (HARNESS, _prof("python3 x", 1, 1.1, 1.1), "browser", 2400, 600.0),
    ("curl -s http://h/x", _prof("curl <path>", 5, 1.2, 296.0), "session", None, 300.0),
    ("curl -s http://h/x", _prof("curl <path>", 5, 0.4, 0.6), "light", None, 0.4),
    ("pytest -q tests/a.py", _prof("pytest -q", 3, 3.0, 4.0), "test_small", 3600, 3.0),
    ("make all", None, "build", 3600, 45.0),
])
def test_the_guess_never_takes_a_helpers_second_for_a_long_job(command, prof, kind, cap, guess):
    assert precheck_learn.guess_runtime_s(command, prof, kind, cap) == guess


def test_reason_is_redacted_before_it_is_cut_and_skips_rule_lines():
    screen = "\n".join(["old line"] * 30 + ["-" * 80, f"export KEY={SECRET}", "  Trust this folder?", "-" * 80, ""])
    said = agent_watch.reason_text(agent_watch.Ending(1, stuck_on="a readable state from the worker", stuck_s=300.4), screen)
    assert said.startswith("the job ended after 300 s of waiting for a readable state from the worker. nothing was pressed there.")
    assert "this folder?" in said and "*" * 8 in said and "q7Rk2Lm9" not in said and "---" not in said
    assert len(said) < 600
    empty = agent_watch.reason_text(agent_watch.Ending(1, stuck_on="x", stuck_s=1), "")
    assert empty.endswith("the worker's screen could not be read.")


@pytest.mark.parametrize("obs,code,waited", [
    (UNKNOWN, 1, "a readable state from the worker"),
    (look(ev.STATE_NEEDS_USER, ev.REASON_PERMISSION), 1, "the owner of that computer to answer a permission screen"),
])
def test_a_job_that_could_not_go_on_tells_the_caller_why_and_presses_nothing(sim, obs, code, waited):
    async def go() -> None:
        async def screen(_name: str) -> str:
            return f"Do you want to proceed?\n token {SECRET}\n 1. Yes\n"

        sim.w.host.agent.deps.screen = screen
        sim.obs = obs
        await sim.start()
        row = await sim.ended()
        assert row.state == HostState.EXITED and row.exit_code == code
        assert f"waiting for {waited}" in row.result_text and "Do you want to proceed?" in row.result_text
        assert "q7Rk2Lm9" not in row.result_text
        assert not sim.typed and not sim.delivered

    run(go())


def test_the_screen_read_is_capture_pane_only(monkeypatch):
    calls: List[Any] = []

    async def fake_run(socket: str, *args: str, timeout: float, **_kwargs: Any) -> run_mod.TmuxRunResult:
        calls.append(args)
        return run_mod.TmuxRunResult(0, b"hello\n", b"")

    monkeypatch.setattr(run_mod, "tmux_run", fake_run)
    manager = SimpleNamespace(tmux_socket_name=lambda: "sock")
    screen = AgentDeps.from_app(SimpleNamespace(state=SimpleNamespace(session_manager=manager))).screen
    assert asyncio.run(screen("w1")) == "hello\n"
    assert calls == [("capture-pane", "-p", "-J", "-t", exact_pane_target("w1"))]
