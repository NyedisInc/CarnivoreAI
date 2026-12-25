
from __future__ import annotations

import asyncio
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from structlog.testing import capture_logs

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_sh_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_sh_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

import uvicorn  # noqa: E402

from src.api import shared_helper_routes as routes  # noqa: E402
from src.config import agent_command as command_module  # noqa: E402
from src.config.agents import AgentsConfig  # noqa: E402
from src.config.mcp import McpConfig  # noqa: E402
from src.core import graceful_shutdown  # noqa: E402
from src.core.account_switch import shared_mcp  # noqa: E402
from src.core.mcp.caller import AgentCaller  # noqa: E402
from src.core.sessions.hook_token_authority import HookTokenAuthority  # noqa: E402
from src.core.shared_helpers import launch_file, named, pool, process  # noqa: E402
from src.main import app  # noqa: E402

TINY = Path(__file__).with_name("tiny_stdio_server.py")
KEY = "fake-key-that-must-never-leave-the-server-0123"
HELPER = {"type": "stdio", "command": sys.executable, "args": [str(TINY)], "env": {"TINY_KEY": KEY}}
REA = {"type": "stdio", "command": "/bin/echo", "args": ["rea"], "env": {"REA_KEY": "x"}}
FILE = {"mcpServers": {"elevenlabs": HELPER, "rea": REA}}


class Pane:

    def __init__(self, port: int, name: str, token: str) -> None:
        self.port, self.name, self.first_byte = port, name, 0.0
        self.headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}",
                        "X-Carnivore-Session": f"ses_{name}", "Mcp-Session-Id": f"label-{name}"}

    def post(self, body: Any, helper: str = "elevenlabs", method: str = "POST", **headers: str) -> tuple[int, list[dict]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request(method, f"/mcp/shared/{helper}", body if isinstance(body, bytes) else json.dumps(body),
                     {**self.headers, **headers})
        reply = conn.getresponse()
        self.first_byte = time.monotonic()
        text = reply.read().decode()
        conn.close()
        if reply.getheader("content-type", "").startswith("text/event-stream"):
            return reply.status, [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
        return reply.status, [json.loads(text)] if text else []

    def call(self, tool: str, number: int = 1, token: Any = None, **args: Any) -> list[dict]:
        params = {"name": tool, "arguments": args, **({"_meta": {"progressToken": token}} if token else {})}
        status, messages = self.post({"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": params})
        assert status == 200
        return messages

    def about(self) -> dict:
        return json.loads(text_of(self.call("about")))


def text_of(messages: list[dict]) -> str:
    return messages[-1]["result"]["content"][0]["text"]


def alive(pid: int) -> bool:
    return subprocess.run(["/bin/ps", "-p", str(pid)], capture_output=True, timeout=10).returncode == 0


def wait_until(check: Any, seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True


def call_is_open() -> bool:
    return any(copy.calls for group in routes.HELPERS._groups.values() for copy in group.copies)


def loads() -> list[int]:
    return sorted((len(copy.calls) for group in routes.HELPERS._groups.values() for copy in group.copies), reverse=True)


def cancel_of(number: int) -> dict:
    return {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": number}}


@pytest.fixture
def panes(monkeypatch, tmp_path):
    owners_file = tmp_path / "carnivore-mcp.json"
    owners_file.write_text(json.dumps(FILE))
    monkeypatch.setenv("CLOUDE_SHARED_MCP_PATH", str(owners_file))
    tokens = HookTokenAuthority(lambda: tmp_path)
    live = {f"carnivore_{n}": [f"ses_{n}"] for n in "ab"}
    minted = {n: tokens.mint(f"ses_{n}", tmux_name=f"carnivore_{n}") for n in "ab"}
    registry = SimpleNamespace(registered_ids_for_tmux_name=lambda name: live.get(name, []), sessions={}, backends={})
    manager = SimpleNamespace(hook_tokens=tokens, _pending_agent_registration={}, _registry=registry, _attention_watcher=None)
    monkeypatch.setattr(app.state, "session_manager", manager, raising=False)
    config = SimpleNamespace(load_auth_config=lambda: SimpleNamespace(mcp=McpConfig()))
    monkeypatch.setattr("src.api.mcp_routes.settings", config)
    monkeypatch.setattr(routes, "settings", config)
    helpers = pool.SharedHelpers()
    monkeypatch.setattr(routes, "HELPERS", helpers)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="warning"))
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_until_complete, args=(server.serve(),), daemon=True)
    thread.start()
    assert wait_until(lambda: server.started, 20), "throwaway server did not start"
    port = server.servers[0].sockets[0].getsockname()[1]
    cutoff = threading.Timer(45, lambda: asyncio.run_coroutine_threadsafe(helpers.stop_all(), loop))
    cutoff.start()
    yield Pane(port, "a", minted["a"]), Pane(port, "b", minted["b"])
    cutoff.cancel()
    asyncio.run_coroutine_threadsafe(helpers.stop_all(), loop).result(20)
    server.should_exit = True
    thread.join(20)


def test_one_copy_answers_two_agents_and_no_answer_crosses(panes):
    a, b = panes
    status, hello = a.post({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
    assert status == 200 and hello[0]["result"]["serverInfo"]["name"] == "tiny"
    assert hello[0]["result"]["capabilities"] == {"tools": {}}, "what cannot reach one agent must not be offered"
    assert b.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[1][0]["result"]["tools"][0]["name"] == "echo"

    def ask(job: tuple[Pane, int]) -> bool:
        pane, number = job
        got = pane.call("echo", number, text=f"{pane.name}{number}")
        return got[-1]["id"] == number and text_of(got) == f"{pane.name}{number}"

    with ThreadPoolExecutor(16) as many:
        assert all(many.map(ask, [(pane, number) for number in range(1, 41) for pane in panes]))
    first, second = a.about(), b.about()
    assert first["pid"] == second["pid"] and first["key"] == KEY


def test_a_long_call_does_not_hold_up_another_agent_and_its_progress_stays_with_it(panes):
    a, b = panes
    with ThreadPoolExecutor(1) as one:
        long_call = one.submit(a.call, "slow", 7, "tok", seconds=6)
        assert wait_until(call_is_open)
        assert wait_until(lambda: a.first_byte, 2), "a long call must start its answer at once, or the client gives up waiting"
        began = time.monotonic()
        short = b.call("echo", 7, "tok", text="quick")
        assert time.monotonic() - began < 4 and not long_call.done()
        assert len(short) == 1 and text_of(short) == "quick"
        note, answer = long_call.result(30)
    assert note["params"] == {"progressToken": "tok", "progress": 1}
    assert answer["id"] == 7 and text_of([answer]) == "slept"


def test_an_agent_can_cancel_only_its_own_call(panes):
    a, b = panes
    cancel = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 5}}
    with ThreadPoolExecutor(1) as one:
        call = one.submit(a.call, "slow", 5, seconds=3)
        assert wait_until(call_is_open)
        assert b.post(cancel) == (202, [])
        time.sleep(0.5)
        assert not call.done(), "another agent's cancel ended this call"
        a.post(cancel)
        assert call.result(1.5) == []
    assert text_of(a.call("echo", 6, text="next")) == "next"


def test_hung_calls_that_were_cancelled_do_not_keep_the_helper_from_other_agents(panes):
    a, b = panes
    with ThreadPoolExecutor(3) as many:
        hung = [many.submit(a.call, "slow", number, seconds=600) for number in (1, 2, 3)]
        assert wait_until(lambda: loads() == [1, 1, 1])
        stuck = [copy._proc.pid for group in routes.HELPERS._groups.values() for copy in group.copies]
        for number in (1, 2, 3):
            a.post(cancel_of(number))
        assert [call.result(5) for call in hung] == [[], [], []]
        began = time.monotonic()
        assert text_of(b.call("echo", text="alive")) == "alive"
        assert time.monotonic() - began < 10
    assert wait_until(lambda: sum(map(alive, stuck)) == 2), "the copy that made room still runs"


def test_a_call_that_waits_behind_a_hung_one_is_told_and_the_next_one_is_answered(panes, monkeypatch):
    monkeypatch.setattr(process, "STUCK_S", 1.0)
    monkeypatch.setattr(pool, "MAX_COPIES", 1)
    a, b = panes
    with ThreadPoolExecutor(1) as one, ThreadPoolExecutor(1) as other:
        one.submit(a.call, "slow", 1, seconds=600)
        assert wait_until(lambda: loads() == [1])
        waiting = other.submit(b.call, "echo", 1, text="behind")
        assert wait_until(lambda: loads() == [2])
        a.post(cancel_of(1))
        assert "stopped during this call" in waiting.result(15)[-1]["error"]["message"]
    assert text_of(b.call("echo", text="alive")) == "alive"


def test_a_helper_that_works_through_its_queue_is_not_taken_for_a_hung_one(panes, monkeypatch):
    monkeypatch.setattr(process, "STUCK_S", 4.0)
    monkeypatch.setattr(process, "STOP_GRACE_S", 0.2)
    monkeypatch.setattr(pool, "MAX_COPIES", 1)
    a, b = panes
    with ThreadPoolExecutor(1) as one, ThreadPoolExecutor(1) as other:
        one.submit(a.call, "slow", 1, seconds=3)
        assert wait_until(lambda: loads() == [1])
        waiting = other.submit(b.call, "slow", 1, seconds=3)
        assert wait_until(lambda: loads() == [2])
        a.post(cancel_of(1))
        assert text_of(waiting.result(20)) == "slept"


def test_a_long_call_is_not_cut_short_by_a_cancelled_one_behind_it(panes, monkeypatch):
    monkeypatch.setattr(process, "STUCK_S", 0.5)
    monkeypatch.setattr(pool, "MAX_COPIES", 1)
    a, b = panes
    with ThreadPoolExecutor(1) as one, ThreadPoolExecutor(1) as other:
        long_call = one.submit(a.call, "slow", 1, seconds=4)
        assert wait_until(lambda: loads() == [1])
        gave_up = other.submit(b.call, "echo", 1, text="behind")
        assert wait_until(lambda: loads() == [2])
        b.post(cancel_of(1))
        assert gave_up.result(5) == [] and text_of(long_call.result(20)) == "slept"


def test_a_crash_fails_the_open_call_and_restarts_with_a_back_off(panes, monkeypatch):
    monkeypatch.setattr(pool, "BACKOFF_FIRST_S", 0.2)
    a, _ = panes
    before = a.about()["pid"]
    assert "stopped during this call" in a.call("die")[-1]["error"]["message"]
    assert a.about()["pid"] != before
    monkeypatch.setattr(pool, "BACKOFF_FIRST_S", 30.0)
    a.call("die")
    began = time.monotonic()
    assert "keeps stopping" in a.call("echo", text="x")[-1]["error"]["message"]
    assert time.monotonic() - began < 2


def test_a_helper_that_asks_its_caller_is_told_not_supported(panes):
    a, _ = panes
    got = a.call("ask")
    assert len(got) == 1
    reply = json.loads(text_of(got))
    assert reply["id"] == "from-helper" and "not supported" in reply["error"]["message"]


def test_a_quiet_helper_stops_and_the_next_call_starts_it(panes, monkeypatch):
    monkeypatch.setattr(pool, "IDLE_S", 0.3)
    a, _ = panes
    first = a.about()["pid"]
    assert wait_until(lambda: not alive(first)), "the quiet helper still runs"
    assert a.about()["pid"] != first


def test_an_agent_goes_on_after_a_server_restart(panes, monkeypatch):
    a, _ = panes
    a.headers["Mcp-Session-Id"] = "from-before-the-restart"
    assert text_of(a.call("echo", text="still here")) == "still here"


def test_a_stop_of_the_server_ends_an_open_call_and_its_helper_at_once(panes, monkeypatch):
    a, _ = panes
    monkeypatch.setattr(graceful_shutdown, "HELPERS", routes.HELPERS)
    with ThreadPoolExecutor(1) as one:
        hung = one.submit(a.call, "slow", 1, seconds=600)
        assert wait_until(lambda: loads() == [1])
        copy = routes.HELPERS._groups["elevenlabs"].copies[0]
        loop = copy._proc._loop
        try:
            loop.call_soon_threadsafe(graceful_shutdown.begin)
            assert "stopped during this call" in hung.result(5)[-1]["error"]["message"]
            began = time.monotonic()
            asyncio.run_coroutine_threadsafe(routes.HELPERS.stop_all(), loop).result(10)
            assert time.monotonic() - began < process.STOP_GRACE_S and not alive(copy._proc.pid)
        finally:
            graceful_shutdown.reset()


def test_the_route_refuses_everyone_else(panes):
    a, b = panes
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert a.post(ask, Authorization="Bearer wrong")[0] == 401
    assert a.post(ask, Authorization=b.headers["Authorization"])[0] == 401
    assert a.post(ask, **{"X-Forwarded-For": "10.0.0.9"})[0] == 403
    assert a.post(ask, Origin="http://localhost")[0] == 403
    assert a.post(ask, helper="rea")[0] == 404
    assert a.post(ask, helper="nothing")[0] == 404
    assert a.post(b"x" * (routes.MAX_BODY_BYTES + 1))[0] == 413
    assert a.post([ask])[0] == 400
    assert a.post(ask, method="GET")[0] == 405
    assert not routes.HELPERS._groups, "a refused request must not start a helper"
    owner = "mcp-token:1"
    for caller in (AgentCaller(owner, owner, owner, token_name="script"), AgentCaller(owner, owner, owner),
                   AgentCaller("ses_a", "carnivore_a", "ses_a", proxied_agent_id=3)):
        with pytest.raises(HTTPException) as refused:
            asyncio.run(routes._pane(caller))
        assert refused.value.status_code == 403


def test_an_agent_that_leaves_while_the_helper_starts_leaves_no_process_behind():
    helper = named.Helper("x", {"command": "/bin/sleep", "args": ["61.375"]})
    agent = pool.Agent("ses_a", None, lambda: "carnivore_a")
    running = lambda: subprocess.run(["/usr/bin/pgrep", "-f", "^/bin/sleep 61.375"], capture_output=True, timeout=10).stdout  # noqa: E731

    async def leave() -> None:
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}}
        asking = asyncio.create_task(anext(pool.SharedHelpers().request(helper, agent, "a", ask)))
        while not await asyncio.to_thread(running):
            await asyncio.sleep(0.05)
        asking.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asking
        await asyncio.sleep(0.5)

    asyncio.run(asyncio.wait_for(leave(), 20))
    assert not running()


def _launch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, servers: dict, url: str | None) -> dict:
    owners_file = tmp_path / "carnivore-mcp.json"
    owners_file.write_text(json.dumps({"mcpServers": servers}))
    monkeypatch.setenv("CLOUDE_SHARED_MCP_PATH", str(owners_file))
    monkeypatch.setattr(command_module, "mcp_config_args", shared_mcp.mcp_config_args)
    line = command_module.agent_command(
        "claude", agents=AgentsConfig(), resolve_state_dir=lambda: str(tmp_path / "state"),
        disable_alternate_screen=lambda: False, carnivore_mcp_url=url, shared_helpers=McpConfig().shared_helpers)
    assert KEY not in line
    copy = tmp_path / "state" / launch_file.FOLDER_NAME / launch_file.FILE_NAME
    if str(copy) not in line:
        assert str(owners_file) in line
        return json.loads(owners_file.read_text())["mcpServers"]
    assert copy.stat().st_mode & 0o777 == 0o600 and KEY not in copy.read_text()
    return json.loads(copy.read_text())["mcpServers"]


def test_a_launch_gets_the_shared_address_and_never_the_key(monkeypatch, tmp_path):
    remote = {"type": "http", "url": "https://example.invalid/mcp"}
    with capture_logs() as logs:
        got = _launch(monkeypatch, tmp_path, {"elevenlabs": HELPER, "rea": REA, "klaviyo": remote}, "http://127.0.0.1:1/mcp")
    assert got["rea"] == REA and got["klaviyo"] == remote
    assert got["elevenlabs"]["url"] == "${CARNIVORE_MCP_URL}/shared/elevenlabs"
    assert got["elevenlabs"]["headers"]["Authorization"] == "Bearer ${CLOUDECODE_HOOK_TOKEN}"
    assert KEY not in str(logs)
    for unlike in ({**HELPER, "cwd": "/x"}, {**HELPER, "args": ["${PWD}"]}, {**HELPER, "command": "no-such-program"}, remote):
        assert _launch(monkeypatch, tmp_path, {"elevenlabs": unlike}, "http://127.0.0.1:1/mcp") == {"elevenlabs": unlike}


def test_a_launch_without_this_servers_address_keeps_its_own_copy(monkeypatch, tmp_path):
    assert _launch(monkeypatch, tmp_path, {"elevenlabs": HELPER}, None) == {"elevenlabs": HELPER}


def test_the_codex_supervisor_gives_the_thread_modules_memory_back(tmp_path):
    code = (
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "from src.core.crosstalk import codex_supervisor as s\n"
        "async def good(): return 'thread-1'\n"
        "async def bad(): raise ValueError('no thread')\n"
        "print(s._prepared_in_child('startup', good), s._prepared_in_child('posture', bad))\n"
        "print([m for m in ('asyncio', 'websockets', 'structlog', 'src.models') if m in sys.modules])\n")
    done = subprocess.run([sys.executable, "-c", code, str(Path(__file__).resolve().parents[3])], cwd=tmp_path,
                          capture_output=True, text=True, timeout=60)
    assert done.stdout.splitlines() == ["thread-1 None", "[]"], done.stderr
    assert "Codex thread posture failed: ValueError: no thread" in done.stderr
