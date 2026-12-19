
from __future__ import annotations

import asyncio
import dataclasses
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.config import settings
from src.core.boot.plugins import _run_one_time_migrations
from src.core.mcp import agent_tool_switches, tools
from src.core.mcp.caller import AgentCaller
from src.core.skills import required
from src.core.swarm import alpha, switch
from src.plugins.host import runtime
from src.plugins.host import state as owner_state

pytestmark = [pytest.mark.real_swarm_switch, pytest.mark.real_agent_tool_switches]

TASK_MANAGER_ID = "taskmanager"
TASK_MANAGER_PREFIX = "task_manager_"
PANE = AgentCaller(session_id="ses_a", tmux_name="carnivore_a", current_session_id="ses_a")
GUIDE = Path(__file__).resolve().parents[3] / "src" / "core" / "skills" / "bundled" / required.REQUIRED_SKILLS[0].folder / "SKILL.md"


def _write_config(swarm_on: bool, tm_box: bool) -> Path:
    path = Path(settings.auth_config_file)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["swarm_switch"] = {"enabled": swarm_on}
    doc["mcp"] = {**(doc.get("mcp") or {}), agent_tool_switches.TASK_MANAGER_FIELD: tm_box}
    path.write_text(json.dumps(doc), encoding="utf-8")
    settings.drop_auth_config_cache()
    return path


def _set_plugin(state_dir: Path, on: bool) -> None:
    manifest = runtime.find(TASK_MANAGER_ID).manifest
    owner_state.update(state_dir, manifest, None, lambda st: replace(st, enabled=on, grants=tuple(manifest.permissions) if on else st.grants))


def _plugin_on(state_dir: Path) -> bool:
    return owner_state.get(state_dir, runtime.find(TASK_MANAGER_ID).manifest).enabled


class _Host:

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.hooks: list[tuple[str, bool]] = []

    def enabled(self, cplug_id: str) -> bool:
        definition = runtime.find(cplug_id)
        return definition is None or owner_state.get(self.state_dir, definition.manifest).enabled

    async def switched(self, cplug_id: str, enabled: bool) -> None:
        self.hooks.append((cplug_id, enabled))

    def publish(self, topic: str) -> None:
        return None


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Host:
    held = _Host(tmp_path / "plugins-state")
    held.state_dir.mkdir()
    monkeypatch.setattr(runtime, "current", lambda: held)
    monkeypatch.setattr(switch.resource_push, "notify", lambda topic: None)
    monkeypatch.setattr("src.core.swarm.push.notify_roster", lambda: None)
    monkeypatch.setattr(switch, "resume", lambda app_state: None)
    return held


def _tm_box_on() -> bool:
    return dataclasses.astuple(agent_tool_switches.current())[0]


def _tm_tools(caller: AgentCaller = PANE) -> set[str]:
    return {d["name"] for d in tools.tool_definitions(caller) if d["name"].startswith(TASK_MANAGER_PREFIX)}


def test_a_boot_with_the_swarm_off_and_the_task_manager_on_changes_neither_and_makes_no_alpha(host: _Host, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write_config(swarm_on=False, tm_box=True)
    _set_plugin(host.state_dir, True)
    made: list[object] = []

    async def run_db(fn: object) -> dict:
        made.append(fn)
        return {"agent": None, "created": False, "refused": ""}

    monkeypatch.setattr(alpha.body, "run_db", run_db)
    monkeypatch.setattr(alpha.profiles, "sync_posture", lambda: None)

    _run_one_time_migrations(SimpleNamespace(datastore_state=SimpleNamespace(fresh_install=False)), host.state_dir)

    settings.drop_auth_config_cache()
    assert json.loads(path.read_text(encoding="utf-8"))["swarm_switch"]["enabled"] is False, "the boot turned the Swarm on"
    assert switch.is_on() is False
    assert _plugin_on(host.state_dir) is True, "the boot turned the Task Manager off"
    assert _tm_box_on() is True
    assert asyncio.run(alpha.ensure_alpha()) is None and made == [], "Alpha was made with the Swarm off"


def test_the_swarm_switch_leaves_the_task_manager_and_its_agent_tools_alone(host: _Host) -> None:
    _write_config(swarm_on=True, tm_box=True)
    _set_plugin(host.state_dir, True)
    assert _tm_tools(), "the Task Manager tools are listed to start with"

    asyncio.run(switch.set_enabled(SimpleNamespace(services=None), False))

    assert switch.is_on() is False
    assert _plugin_on(host.state_dir) is True and host.hooks == []
    assert _tm_box_on() is True and _tm_tools()
    asyncio.run(switch.set_enabled(SimpleNamespace(services=None), True))
    assert _plugin_on(host.state_dir) is True and host.hooks == []


@pytest.mark.parametrize("swarm_on", [True, False])
def test_the_task_manager_plugin_off_hides_its_agent_tools_whatever_the_swarm(host: _Host, swarm_on: bool) -> None:
    _write_config(swarm_on=swarm_on, tm_box=True)
    _set_plugin(host.state_dir, False)
    assert _tm_tools() == set()
    _set_plugin(host.state_dir, True)
    assert _tm_tools(), "its own switch brings the tools back, Swarm on or off"


def test_the_agent_tools_box_still_decides_the_task_manager_tools(host: _Host) -> None:
    _write_config(swarm_on=True, tm_box=False)
    _set_plugin(host.state_dir, True)
    assert _tm_box_on() is False and _tm_tools() == set()


def test_the_rules_say_terminal_first_and_drop_the_card_only_wording() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    for old in ("not by reading the terminal", "Answer in the Task Manager, not the terminal", "tell the Task Manager, not the terminal",
                "not in the terminal"):
        assert old not in text, old
    assert "ALWAYS ask in the terminal" in text and "An answer from either place counts" in text
