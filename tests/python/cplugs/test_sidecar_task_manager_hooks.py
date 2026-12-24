
from __future__ import annotations

import asyncio
import importlib.util
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterator, Optional

import pytest

from src.plugins import sdk_py
from src.plugins.host import sidecar_spec
from src.plugins.host.plugin_manifest import SidecarManifestError, load_sidecar_manifest
from src.plugins.host.sidecar_registry import SidecarDefinition
from src.plugins.host.sidecar_task_manager import SERVICE_CALL, SidecarReviewGuard, SidecarTaskManager, contract_params
from src.plugins.host.sidecar_task_manager_decl import COMMAND_ACTION_SLOT, GUIDE_SLOT, REVIEW_GUARD_SERVICE
from src.plugins.runtime.process import ProcessEnded
from src.plugins.sdk import task_manager_seams as seams
from src.plugins.taskmanager.public import TaskManagerError
from tests.python.cplugs.taskmanager.test_task_manager_mcp import manager  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_owner_guards import _item
from tests.python.cplugs.taskmanager.review_text import REVIEW_TEXT

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "cplugs" / "tmhooks"
PLUGIN = "tmhooks"
SLOTS = frozenset({GUIDE_SLOT, COMMAND_ACTION_SLOT})


def load_example(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setitem(sys.modules, "cplug_sdk", sdk_py)
    spec = importlib.util.spec_from_file_location("tmhooks_main_under_test", FIXTURE / "tmhooks_main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ExampleProcess:

    def __init__(self, plugin: Any, delay: float = 0.0, crash: bool = False) -> None:
        self.plugin, self.delay, self.crash, self.ended, self.asks = plugin, delay, crash, None, 0

    async def request(self, method: str, params: Dict[str, Any], timeout: float = 5.0) -> Any:
        self.asks += 1
        if self.crash:
            raise ProcessEnded("exited")
        if self.delay:
            await asyncio.sleep(self.delay)
        return await asyncio.wait_for(self.plugin.handle(method, params), timeout)


@pytest.fixture
def host_loop() -> Iterator[asyncio.AbstractEventLoop]:
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


@pytest.fixture(autouse=True)
def clean_seams() -> Iterator[None]:
    yield
    seams.unregister_write_guard(PLUGIN)
    seams.unregister_guide_section(PLUGIN)


def definition() -> SidecarDefinition:
    manifest = load_sidecar_manifest(FIXTURE, PLUGIN)
    from dataclasses import replace  # noqa: PLC0415

    return SidecarDefinition(manifest=replace(manifest, tier="local"), item_id=f"local/{PLUGIN}", install_key="uuid-1", code_root=FIXTURE,
                             folder=FIXTURE, publisher_key_id="local")


def hooks_for(loop: asyncio.AbstractEventLoop, proc: Optional[ExampleProcess]) -> SidecarTaskManager:
    return SidecarTaskManager(lambda pid: proc, loop, lambda: None)


def test_the_manifest_declares_the_seams_and_reads_the_guide_file():
    decl = load_sidecar_manifest(FIXTURE, PLUGIN).task_manager
    assert decl is not None and decl.review_guard
    assert decl.guide.key == "tmhooks" and "BLOCK-REVIEW" in decl.guide.text
    assert [a.id for a in decl.command_actions] == ["run"] and decl.command_actions[0].claims("tmhooks greet")
    assert not decl.command_actions[0].claims("rm -rf ~")


def _variant(tmp_path: Path, old: str, new: str) -> Path:
    import shutil  # noqa: PLC0415

    root = tmp_path / PLUGIN
    shutil.copytree(FIXTURE, root)
    text = (root / "carnivore.toml").read_text()
    assert old in text
    (root / "carnivore.toml").write_text(text.replace(old, new))
    return root


def test_the_seams_are_refused_without_the_hooks_permission(tmp_path: Path):
    root = _variant(tmp_path, 'app = ["taskmanager.hooks", "sessions.run_hidden"]', 'app = ["sessions.run_hidden"]')
    with pytest.raises(SidecarManifestError, match="taskmanager.hooks"):
        load_sidecar_manifest(root, PLUGIN)


def test_an_unknown_task_manager_slot_is_refused(tmp_path: Path):
    root = _variant(tmp_path, '[[ui.contribute."taskmanager.guide"]]', '[[ui.contribute."taskmanager.anything"]]')
    with pytest.raises(SidecarManifestError, match="not a Task Manager slot"):
        load_sidecar_manifest(root, PLUGIN)


def test_buttons_without_the_click_contract_are_refused(tmp_path: Path):
    root = _variant(tmp_path, 'name = "taskmanager.command_action.v1"\nmethods = ["run"]\n', 'name = "tmhooks.other"\nmethods = ["run"]\n')
    with pytest.raises(SidecarManifestError, match="taskmanager.command_action.v1"):
        load_sidecar_manifest(root, PLUGIN)


def test_no_plugin_may_call_a_host_contract_over_the_bus(tmp_path: Path):
    from src.plugins.host.plugin_bus import PluginBus  # noqa: PLC0415
    from src.plugins.runtime import guards  # noqa: PLC0415

    bus = PluginBus(host=SimpleNamespace(), state_dir=lambda: tmp_path, supervisor_getter=lambda: None,
                    safe_mode_getter=lambda: {}, on_loop=lambda fn, *a: fn(*a), definitions_getter=lambda: [definition()])
    with pytest.raises(guards.Refused) as exc:
        asyncio.run(bus.call_service(SimpleNamespace(plugin_id="other"), REVIEW_GUARD_SERVICE, "check", {}))
    assert exc.value.code == "permission_denied" and exc.value.data["reason"] == "host_contract"


def test_a_granted_plugin_registers_its_section_and_guard_and_withdraws_them_on_stop(monkeypatch, host_loop):
    hooks = hooks_for(host_loop, ExampleProcess(load_example(monkeypatch).plugin))
    assert hooks.started(definition(), frozenset({"taskmanager.hooks"}), SLOTS)
    section = next(s for s in seams.guide_sections() if s.plugin == PLUGIN)
    assert section.key == "tmhooks" and "third-party plugin tmhooks" in section.text
    assert PLUGIN in dict(seams.write_guards())
    assert [a["id"] for a in hooks.command_actions()] == ["run"]
    hooks.stopped(PLUGIN)
    assert all(s.plugin != PLUGIN for s in seams.guide_sections()) and PLUGIN not in dict(seams.write_guards())
    assert hooks.command_actions() == []


def test_an_ungranted_plugin_registers_nothing(monkeypatch, host_loop):
    hooks = hooks_for(host_loop, ExampleProcess(load_example(monkeypatch).plugin))
    assert not hooks.started(definition(), frozenset({"sessions.run_hidden"}), SLOTS)
    assert PLUGIN not in dict(seams.write_guards()) and hooks.command_actions() == []


def test_an_unticked_slot_keeps_its_contribution_out_while_the_guard_stands(monkeypatch, host_loop):
    hooks = hooks_for(host_loop, ExampleProcess(load_example(monkeypatch).plugin))
    assert hooks.started(definition(), frozenset({"taskmanager.hooks"}), frozenset())
    assert all(s.plugin != PLUGIN for s in seams.guide_sections()) and hooks.command_actions() == []
    assert PLUGIN in dict(seams.write_guards())


def test_the_plugin_reason_refuses_an_agent_move_to_review_in_the_real_store(manager, monkeypatch, host_loop):  # noqa: F811
    hooks = hooks_for(host_loop, ExampleProcess(load_example(monkeypatch).plugin))
    hooks.started(definition(), frozenset({"taskmanager.hooks"}), SLOTS)
    store, item = _item(manager, "ship it, BLOCK-REVIEW")
    with pytest.raises(TaskManagerError, match="tmhooks: the item still says BLOCK-REVIEW"):
        store.update(item, actor="claude", state="review", review_fields={**REVIEW_TEXT, "review_description": "done"})
    assert store.item(item)["state"] == "open"
    clean_store, clean_item = _item(manager, "ship it")
    assert clean_store.update(clean_item, actor="claude", state="review", review_fields={**REVIEW_TEXT, "review_description": "done"})["state"] == "review"


def _check(state_after: str = "review") -> seams.WriteCheck:
    return seams.WriteCheck(op=seams.UPDATE, item_id=1, state_before="open", state_after=state_after, texts=("BLOCK-REVIEW",), written=(),
                            thread=lambda: ())


def _guard(loop: asyncio.AbstractEventLoop, proc: ExampleProcess, timeout: float = 0.2) -> SidecarReviewGuard:
    async def ask(check: Dict[str, Any]) -> Optional[str]:
        return (await proc.request(SERVICE_CALL, contract_params(REVIEW_GUARD_SERVICE, "check", check)))["reason"]
    return SidecarReviewGuard(PLUGIN, ask, loop, timeout=timeout, cooldown=60.0)


def test_a_slow_plugin_lets_the_write_stand_within_the_bound_then_is_skipped(monkeypatch, host_loop):
    proc = ExampleProcess(load_example(monkeypatch).plugin, delay=5.0)
    guard = _guard(host_loop, proc)
    began = time.monotonic()
    assert guard.check(_check()) is None
    assert time.monotonic() - began < 1.0
    assert guard.check(_check()) is None and proc.asks == 1


def test_a_crashed_plugin_lets_the_write_stand(monkeypatch, host_loop):
    hooks = hooks_for(host_loop, ExampleProcess(load_example(monkeypatch).plugin, crash=True))
    hooks.started(definition(), frozenset({"taskmanager.hooks"}), SLOTS)
    assert dict(seams.write_guards())[PLUGIN].check(_check()) is None


def test_a_guard_asked_on_the_loop_thread_is_skipped_not_deadlocked(monkeypatch, host_loop):
    guard = _guard(host_loop, ExampleProcess(load_example(monkeypatch).plugin))
    answer = asyncio.run_coroutine_threadsafe(asyncio.sleep(0, result=None), host_loop)
    answer.result(1)
    on_loop = asyncio.run_coroutine_threadsafe(_call_on_loop(guard), host_loop).result(2)
    assert on_loop is None


async def _call_on_loop(guard: SidecarReviewGuard) -> Optional[str]:
    return guard.check(_check())


def test_a_declaring_plugin_is_resident():
    spec = sidecar_spec.build_spec(definition(), frozenset({"taskmanager.hooks"}), {})
    assert spec.resident


def test_the_supervisor_spawns_a_resident_plugin_at_activation(tmp_path):
    from src.plugins.runtime.supervisor import Supervisor  # noqa: PLC0415

    sup = Supervisor(tmp_path, "1.0", SimpleNamespace(), lambda *a: None, lambda pid: {}, lambda e: None, safe_mode=False)
    spawned = []

    async def judge(spec):
        return None

    async def enable(spec):
        spawned.append(spec.ctx.plugin_id)
        return "running"

    sup._judge, sup._enable_locked = judge, enable
    from dataclasses import replace  # noqa: PLC0415

    spec = replace(sidecar_spec.build_spec(definition(), frozenset({"taskmanager.hooks"}), {}), subscriptions=frozenset(), timers={})
    assert asyncio.run(sup.activate(spec)) == "running" and spawned == [PLUGIN]
