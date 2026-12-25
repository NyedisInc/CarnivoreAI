
from __future__ import annotations

import asyncio
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.api import shared_helper_routes as routes
from src.config.mcp import McpConfig
from src.core.attention.restart_floor import RestartFloors, restart_bracket
from src.core.session_titles import remote_control_launch
from src.core.sessions import session_events
from src.core.shared_helpers import launch_file, named, pool, shell_values, start
from src.main import app
from tests.python.shared_helpers.test_shared_helpers import FILE, HELPER, alive, panes, text_of, wait_until  # noqa: F401

REA = "per-agent:plugin:rea:rea"
PERPLEXITY = "plugin:perplexity:perplexity"
SHELL = {"PATH": "/usr/bin:/bin", "PPLX_KEY": "fake-pplx", "REA_LEVEL": "2", "JAVA_HOME": "/jdk", "AWS_SECRET": "fake-aws"}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
HELLO = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}


@pytest.fixture(autouse=True)
def owners_shell(monkeypatch):
    monkeypatch.setattr(shell_values, "SHELL", shell_values.ShellValues())
    monkeypatch.setattr(shell_values, "_ask_shell", lambda: dict(SHELL))


@pytest.fixture
def own(panes, monkeypatch, tmp_path):  # noqa: F811
    for name in "ab":
        (tmp_path / name).mkdir()
    registry = app.state.session_manager._registry
    registry.sessions = {f"ses_{name}": SimpleNamespace(working_dir=tmp_path / name) for name in "ab"}
    marked = McpConfig(shared_helpers=["per-agent:elevenlabs"])
    monkeypatch.setattr(routes, "settings", SimpleNamespace(load_auth_config=lambda: SimpleNamespace(mcp=marked)))
    routes.HELPERS._folder = lambda: tmp_path / "saved"
    return panes


def running() -> list[int]:
    return [copy._proc.pid for group in routes.HELPERS._groups.values() for copy in group.copies]


def names(pane) -> list[str]:
    return [tool["name"] for tool in pane.post(LIST)[1][0]["result"]["tools"]]


def test_an_agent_that_only_lists_starts_nothing_and_one_that_calls_gets_its_own(own, tmp_path, monkeypatch):
    monkeypatch.setenv("SERVER_SECRET", "must-not-arrive")
    a, b = own
    with ThreadPoolExecutor(2) as many:
        hellos = list(many.map(lambda pane: pane.post(HELLO)[1][0]["result"], own))
    assert hellos[0] == hellos[1] and hellos[0]["serverInfo"]["name"] == "tiny"
    assert "about" in names(a) and names(a) == names(b)
    assert wait_until(lambda: not routes.HELPERS._stops) and running() == [], "listing must leave no process behind"
    first = a.about()
    assert first["cwd"] == str((tmp_path / "a").resolve()) and len(running()) == 1
    assert "SERVER_SECRET" not in first["names"] and "AWS_SECRET" not in first["names"] and "JAVA_HOME" in first["names"]
    second = b.about()
    assert second["pid"] != first["pid"] and second["cwd"] == str((tmp_path / "b").resolve())
    assert a.about()["pid"] == first["pid"], "its state is in that one process"


def test_a_helper_whose_tools_changed_while_it_runs_is_asked_live(own):
    a, b = own
    before = names(a)
    a.call("grow")
    assert names(a) == [*before, "grown"] and names(b) == before


def test_the_saved_copy_is_made_again_when_the_program_changes(own, tmp_path, monkeypatch):
    a, _ = own
    assert "extra" not in names(a)
    file = {"mcpServers": {"elevenlabs": {**HELPER, "args": [*HELPER["args"], "extra"]}}}
    (tmp_path / "carnivore-mcp.json").write_text(json.dumps(file))
    assert "extra" in names(a)


def test_a_process_ends_with_its_agent_and_with_a_new_claude_in_the_same_pane(own, monkeypatch):
    a, b = own
    first, other = a.about()["pid"], b.about()["pid"]
    a.post(HELLO)
    assert wait_until(lambda: not alive(first)), "a new claude in the pane must not get the old one's state"
    second = a.about()["pid"]
    loop = next(iter(routes.HELPERS._groups[pool._own_key("elevenlabs", "ses_b")].copies))._proc._loop
    ended = session_events.SessionEvent(session_events.ENDED, "carnivore_a")
    asyncio.run_coroutine_threadsafe(routes.HELPERS._on_session_event(ended), loop).result(5)
    assert wait_until(lambda: not alive(second)) and alive(other)
    monkeypatch.setattr(app.state.session_manager._registry, "registered_ids_for_tmux_name", lambda name: [])
    loop.call_soon_threadsafe(routes.HELPERS._check_agents)
    assert wait_until(lambda: not alive(other)), "nobody tells of a sleeping agent, so it has to be looked for"


def test_a_process_ends_with_a_restart_whose_new_program_never_connects(own):
    a, b = own
    pids = a.about()["pid"], b.about()["pid"]
    manager, floors, backend = app.state.session_manager, RestartFloors(), SimpleNamespace()
    manager._registry.backends["ses_a"] = backend
    manager._attention_watcher = watcher = SimpleNamespace(
        process_floor_for=floors.floor_for, abandon_process_floor=floors.abandon,
        invalidate_session=lambda session_id: floors.stamp(session_id, datetime.now(timezone.utc)))
    loop = next(iter(routes.HELPERS._groups[pool._own_key("elevenlabs", "ses_a")].copies))._proc._loop

    async def look() -> None:
        routes.HELPERS._check_agents()

    for replaced in (False, True):
        with restart_bracket(watcher, backend, "ses_a") as window:
            window.replaced = replaced
            asyncio.run_coroutine_threadsafe(look(), loop).result(5)
            assert len(running()) == 2, "whether the old program is gone is not known yet"
        asyncio.run_coroutine_threadsafe(look(), loop).result(5)
        assert len(running()) == (1 if replaced else 2)
    assert wait_until(lambda: not alive(pids[0])) and alive(pids[1])


def test_a_crash_ends_only_that_agents_call_and_its_next_call_starts_again(own, monkeypatch):
    monkeypatch.setattr(pool, "BACKOFF_FIRST_S", 0.1)
    a, b = own
    first, other = a.about()["pid"], b.about()["pid"]
    assert "stopped during this call" in a.call("die")[-1]["error"]["message"]
    assert a.about()["pid"] != first and b.about()["pid"] == other


def test_a_helper_gets_its_own_values_of_the_shell_and_no_other_helpers():
    entry = {"command": "/bin/echo", "env": {"KEY": "${PPLX_KEY}", "WAIT": "${PPLX_WAIT:-60}"}}
    pplx = start.prepare(named.Helper("perplexity", entry, plugin=PERPLEXITY))
    rea = start.prepare(named.Helper("rea", {"command": "/bin/echo"}, per_agent=True, plugin="plugin:rea:rea"))
    assert (pplx.env["KEY"], pplx.env["WAIT"], pplx.env["PATH"]) == ("fake-pplx", "60", SHELL["PATH"])
    assert rea.env["REA_LEVEL"] == "2" and "fake-pplx" not in rea.env.values() and "REA_LEVEL" not in pplx.env
    with pytest.raises(start.HelperError, match="startup files do not set"):
        start.prepare(named.Helper("x", {"command": "/bin/echo", "env": {"K": "${NOT_THERE}"}}, plugin="plugin:x:x"))


def test_an_old_answer_of_the_shell_is_used_at_once_and_a_changed_startup_file_is_not(monkeypatch):
    asked = frozenset({"PPLX_KEY"})
    answers, stamps = iter(["old", "renewed", "after the edit"]), [1]
    monkeypatch.setattr(shell_values, "_startup_files", lambda: tuple(stamps))
    monkeypatch.setattr(shell_values, "_ask_shell", lambda: {**SHELL, "PPLX_KEY": next(answers)})
    monkeypatch.setattr(shell_values, "FRESH_S", 0.0)
    assert shell_values.SHELL.read(asked)["PPLX_KEY"] == "old"
    monkeypatch.setattr(shell_values, "FRESH_S", 600.0)
    assert wait_until(lambda: shell_values.SHELL._values["PPLX_KEY"] == "renewed")
    stamps.append(2)
    assert shell_values.SHELL.read(asked)["PPLX_KEY"] == "after the edit"
    monkeypatch.setattr(shell_values, "_ask_shell", dict)
    stamps.append(3)
    assert shell_values.SHELL.read(asked)["PPLX_KEY"] == "after the edit", "a failed shell must not take the values away"


def test_an_installed_package_starts_without_npx_and_any_other_line_as_before(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    npx, node = tmp_path / "bin" / "npx", tmp_path / "bin" / "node"
    npx.parent.mkdir()
    for program in (npx, node):
        program.write_text("#!/bin/sh\n")
        program.chmod(0o755)

    def install(line: str, package: str, version: str) -> Path:
        folder = tmp_path / ".npm/_npx" / hashlib.sha512(line.encode()).hexdigest()[:16] / "node_modules" / package
        folder.mkdir(parents=True)
        (folder / "package.json").write_text(json.dumps({"version": version, "bin": {"tool": "main.js"}}))
        (folder / "main.js").write_text("#!/usr/bin/env node\n")
        return folder / "main.js"

    tool, scoped = install("tool@1.2.3", "tool", "1.2.3"), install("@some/tool", "@some/tool", "4.0.0")
    install("wrong@1.0.0", "wrong", "2.0.0")
    assert start.installed_package(str(npx), ["-y", "tool@1.2.3", "mcp"]) == ([str(node), str(tool.resolve()), "mcp"], "1.2.3")
    assert start.installed_package(str(npx), ["-y", "@some/tool"]) == ([str(node), str(scoped.resolve())], "4.0.0")
    for line in (["-y", "tool@latest"], ["-y", "wrong@1.0.0"], ["-y", "missing@1.0.0"], ["--package", "tool@1.2.3", "tool"], []):
        assert start.installed_package(str(npx), line) is None
    entry = {"command": str(npx), "args": ["-y", "missing@1.0.0"]}
    assert start.prepare(named.Helper("x", entry)).argv == (str(npx), "-y", "missing@1.0.0")


@pytest.fixture
def plugins(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLOUDE_SHARED_MCP_PATH", str(tmp_path / "carnivore-mcp.json"))
    (tmp_path / "carnivore-mcp.json").write_text(json.dumps(FILE | {"mcpServers": {"elevenlabs": HELPER}}))
    monkeypatch.setattr(remote_control_launch, "_probed_version", lambda: (2, 1, 358))
    claude, market, cache = home / ".claude", home / "market", home / "cache"
    files = {
        claude / "skills/rea/.claude-plugin/plugin.json": {"name": "rea"},
        claude / "skills/rea/.mcp.json": {"mcpServers": {"rea": {"command": "/bin/echo", "args": ["${CLAUDE_PLUGIN_ROOT}/x"]}}},
        claude / "settings.json": {"enabledPlugins": {"perplexity@market": True}},
        claude / "plugins/installed_plugins.json": {"plugins": {"perplexity@market": [{"installPath": str(cache)}]}},
        claude / "plugins/known_marketplaces.json": {"market": {"installLocation": str(market)}},
        market / ".claude-plugin/marketplace.json": {"plugins": [{"name": "perplexity", "mcpServers": {
            "perplexity": {"command": "/bin/echo", "env": {"KEY": "${PPLX_KEY}"}}}}]},
        home / ".claude.json": {}, home / "code/keep.json": {}, cache / "keep.json": {},
    }
    for path, doc in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc))
    start.warm([REA, PERPLEXITY])
    assert wait_until(lambda: shell_values.SHELL.known(frozenset({"PPLX_KEY", "REA_"})) is not None)
    return home


def launched(home: Path, *args: str, env: dict | None = None, flags: tuple = ()) -> list[str]:
    with remote_control_launch.launching_in(None):
        return launch_file.with_plugin_helpers(list(args), [REA, PERPLEXITY], profile_flags=flags, profile_env=env,
                                               working_dir=str(home / "code"))


def served(args: list[str]) -> list[str]:
    configs = [json.loads(arg.split("=", 1)[1]) for arg in args if arg.startswith("--mcp-config=")]
    entries = configs[0]["mcpServers"] if configs else {}
    denied = json.loads(args[args.index("--settings") + 1])["deniedMcpServers"] if "--settings" in args else []
    assert sorted(entry["serverName"] for entry in denied) == sorted(f"plugin:{name}:{name}" for name in entries)
    assert all(entry["url"] == "${CARNIVORE_MCP_URL}/shared/" + name for name, entry in entries.items())
    return sorted(entries)


def test_a_launch_gets_plugin_helpers_from_this_server_and_turns_the_plugins_copies_off(plugins):
    before = {path: path.read_bytes() for path in plugins.rglob("*.json")}
    args = launched(plugins, "--resume", "u", "--settings", '{"hooks":{}}')
    assert served(args) == ["perplexity", "rea"] and "fake-pplx" not in str(args)
    assert json.loads(args[args.index("--settings") + 1])["hooks"] == {}
    assert {path: path.read_bytes() for path in plugins.rglob("*.json")} == before
    found = {name: named.find(name, [REA, PERPLEXITY]) for name in ("rea", "perplexity")}
    assert found["rea"].per_agent and found["rea"].entry["args"] == [str((plugins / ".claude/skills/rea").resolve()) + "/x"]
    assert not found["perplexity"].per_agent and named.find("rea", ["elevenlabs"]) is None


def test_a_helper_switched_off_under_its_new_name_stays_off_after_a_restart(plugins):
    config = plugins / ".claude.json"

    def switched_off(name: str, folder: Path = plugins / "code", **entry: dict) -> None:
        config.write_text(json.dumps({"projects": {str(folder): {"disabledMcpServers": [name], **entry}}}))

    for name in ("rea", "perplexity"):
        switched_off(name)
        assert served(launched(plugins)) == ["perplexity", "rea"], "the plugin's copy must stay denied"
    switched_off("rea", mcpServers={"rea": HELPER})
    assert served(launched(plugins)) == ["perplexity"], "that switch was for his own server of the same name"
    (plugins / "real").mkdir()
    (plugins / "code/keep.json").unlink()
    (plugins / "code").rmdir()
    (plugins / "code").symlink_to(plugins / "real")
    switched_off("plugin:rea:rea", (plugins / "real").resolve())
    assert served(launched(plugins)) == ["perplexity"], "claude writes the entry of a linked folder under its real path"


def test_a_helper_switched_off_in_a_repository_is_off_in_its_subfolders_and_worktrees(plugins):
    main, tree = plugins / "main", plugins / "code"
    record = main / ".git/worktrees/code"
    record.mkdir(parents=True)
    (main / "sub").mkdir()
    (record / "gitdir").write_text(f"{tree / '.git'}\n")
    (tree / ".git").write_text(f"gitdir: {record}\n")
    assert served(launched(plugins)) == ["perplexity", "rea"]
    (plugins / ".claude.json").write_text(json.dumps({"projects": {str(main.resolve()): {"disabledMcpServers": ["plugin:rea:rea"]}}}))
    assert served(launched(plugins)) == ["perplexity"], "a worktree"
    with remote_control_launch.launching_in(None):
        args = launch_file.with_plugin_helpers([], [REA, PERPLEXITY], working_dir=str(main / "sub"))
    assert served(args) == ["perplexity"], "a subfolder"


def test_a_launch_is_left_alone_where_the_agent_would_not_have_had_that_very_helper(plugins, monkeypatch):
    claude, project = plugins / ".claude", plugins / "code/.claude"
    for unlike in (["--strict-mcp-config"], ["--setting-sources", "project"], ["--settings", "not json"],
                   ["--settings", '{"allowedMcpServers":[]}']):
        assert launched(plugins, *unlike) == unlike
    for flags in (("--strict-mcp-config",), ("--settings", '{"permissions":{"deny":["Bash"]}}')):
        assert launched(plugins, flags=flags) == [], "a second --settings would undo the profile's own"
    assert served(launched(plugins, env={"PPLX_KEY": "another"})) == ["rea"]
    project.mkdir()
    (project / "settings.json").write_text('{"enabledPlugins": {"perplexity@market": false}}')
    assert served(launched(plugins)) == ["rea"]
    (project / "settings.json").unlink()
    state = {"projects": {str(plugins / "code"): {"disabledMcpServers": ["plugin:rea:rea"]}}, "mcpServers": {"perplexity": HELPER}}
    (plugins / ".claude.json").write_text(json.dumps(state))
    assert launched(plugins) == []
    (plugins / ".claude.json").write_text("{}")
    (claude / "skills/rea/.mcp.json").write_text('{"mcpServers": {"rea": {"command": "no-such-program"}}}')
    assert served(launched(plugins)) == ["perplexity"]
    monkeypatch.setattr(remote_control_launch, "_probed_version", lambda: (2, 1, 346))
    assert launched(plugins) == []
