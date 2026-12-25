
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, List

import httpx
import pytest
from fastapi import FastAPI

from src.api.auth import require_auth
from src.plugins.host import mcp as host_mcp
from src.plugins.host import owner_switch, plugin_channels, routes as host_routes, runtime, sidecar_index, sidecar_registry
from tests.python.plugin_health.world import make_world

BASE = "/api/v1/cplugs/clock"


class SlowCatalog:

    def __init__(self) -> None:
        self.verified: Any = None
        self.versions: frozenset = frozenset()
        self.answered = asyncio.Event()

    def snapshot(self) -> Any:
        return SimpleNamespace(verified=self.verified)

    async def get(self) -> Any:
        await self.answered.wait()
        return self.snapshot()

    def revoked_sets(self, verified: Any) -> tuple:
        return frozenset(), self.versions

    def answer(self, *revoked: str) -> None:
        self.versions = frozenset(revoked)
        self.verified = SimpleNamespace(generated_at=datetime.now(timezone.utc))
        self.answered.set()


@pytest.fixture
def boot(tmp_path, monkeypatch):
    def run(body: Callable[[Any, SlowCatalog, httpx.AsyncClient], Awaitable[None]], *, catalog: bool = True, local: bool = False) -> None:
        w = make_world(tmp_path, real_host=True)
        if catalog:
            w.install_catalog("acme/clock", enabled=True)
        if local:
            w.install_catalog("local/desk", enabled=True)
        owner_switch.write(w.state, True)
        w.settle()

        async def go() -> None:
            app = FastAPI()
            app.include_router(host_routes.router, prefix="/api/v1")
            app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
            app.state.cplug_host, app.state.sidecar_runtime, w.host.app = w.host, w.rt, app
            monkeypatch.setattr(runtime, "host_for", lambda _app: w.host)
            monkeypatch.setattr(runtime, "current", lambda: w.host)
            w.reports, w.spawned = [], []
            monkeypatch.setattr("src.core.plugin_health.boot.log_report", w.reports.append)

            async def spawn(spec: Any) -> str:
                w.spawned.append(spec.ctx.plugin_id)
                w.rt.supervisor._state[spec.ctx.plugin_id] = "running"
                return "running"

            monkeypatch.setattr(w.rt.supervisor, "_spawn", spawn)
            w.rt.loop, slow = asyncio.get_running_loop(), SlowCatalog()
            w.rt.index = sidecar_index.IndexAdapter(w.rt, slow)
            await asyncio.wait_for(w.rt.start(), 5)
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as http:
                    await body(w, slow, http)
            finally:
                await asyncio.wait_for(w.rt.stop(), 5)

        try:
            asyncio.run(go())
        finally:
            sidecar_registry.install(None)

    return run


async def still_waits(*tasks: asyncio.Task) -> bool:
    done, _pending = await asyncio.wait(tasks, timeout=0.1)
    return not done


def test_the_boot_returns_first_and_every_door_waits_for_the_verdict(boot):
    async def body(w, slow, http) -> None:
        sup = w.rt.supervisor
        row = (await http.get(BASE)).json()
        assert (row["process"], row["state"]) == ("starting", "active") and w.reports == []
        assert not sup.available("clock")
        call, agent = asyncio.create_task(sup.ensure("clock")), asyncio.create_task(host_mcp.boot_judged())
        assert await still_waits(call, agent) and w.spawned == []
        assert await sup.deliver_event("clock", "feed.meta", 1, {}) is False
        slow.answer()
        await asyncio.wait_for(asyncio.gather(call, agent), 5)
        assert w.spawned == ["clock"]
        await asyncio.wait_for(w.rt._boot_activation, 5)
        assert len(w.reports) == 1 and w.reports[0].counts()["on"] >= 1

    boot(body)


def test_a_plugin_the_fresh_index_revokes_never_starts_and_serves_nothing(boot):
    async def body(w, slow, http) -> None:
        doors = [asyncio.create_task(http.get(f"{BASE}/ui/widget")), asyncio.create_task(http.post(f"{BASE}/view/main/ticket")),
                 asyncio.create_task(http.post(f"{BASE}/webhook/ping")), asyncio.create_task(w.rt.supervisor.ensure("clock"))]
        assert await still_waits(*doors)
        slow.answer("acme/clock@1.0.0")
        ui, _view, _hook, process = await asyncio.wait_for(asyncio.gather(*doors), 5)
        assert ui.status_code == 409 and process is None
        assert w.rt.supervisor.state("clock") == "revoked" and w.spawned == []

    boot(body)


def test_a_message_to_a_revoked_plugins_channel_waits_and_is_refused(boot, monkeypatch):
    async def body(w, slow, _http) -> None:
        async def sent(*_a: Any) -> Any:
            raise AssertionError("a revoked plugin's channel was used")

        sender = plugin_channels.PluginChannelSender(w.host, "clock", "ops", {"url": "https://hooks.example.com/x"})
        monkeypatch.setattr(sender, "_send_declarative", sent)
        message = asyncio.create_task(sender.send(plugin_channels.NotifyEvent(type_id="t", kind="t", title="hi", ts=1.0), {}, {}))
        assert await still_waits(message)
        slow.answer("acme/clock@1.0.0")
        result = await asyncio.wait_for(message, 5)
        assert (result.ok, result.detail) == (False, "plugin_disabled")

    boot(body)


def test_a_catalog_that_never_answers_holds_the_plugin_down_not_the_app(boot, monkeypatch):
    monkeypatch.setattr(sidecar_index, "ENSURE_TIMEOUT_SECONDS", 0.3)

    async def body(w, _slow, _http) -> None:
        assert w.rt.supervisor.state("clock") == "starting"
        assert await asyncio.wait_for(w.rt.supervisor.ensure("clock"), 5) is None
        assert w.rt.supervisor.state("clock") == "index_expired" and w.spawned == []
        assert "cplug.clock.index_expired" in [key for key, _ in w.alerts]

    boot(body)


@pytest.mark.parametrize("choice, state", [("off", "disabled"), ("pause", "paused"), ("safe mode", "disabled (safe mode)")])
def test_what_the_owner_chose_while_it_waited_stands(boot, choice, state):
    async def body(w, slow, _http) -> None:
        sup = w.rt.supervisor
        waiting = asyncio.create_task(sup.ensure("clock"))
        assert await still_waits(waiting)
        if choice == "off":
            await sup.disable("clock")
        elif choice == "pause":
            await sup.pause("clock")
        else:
            await w.rt.set_safe_mode(True)
        assert await asyncio.wait_for(waiting, 5) is None
        slow.answer()
        await asyncio.wait_for(w.rt._boot_activation, 5)
        assert sup.state("clock") == state and await asyncio.wait_for(sup.ensure("clock"), 5) is None and w.spawned == []
        assert w.alerts == []

    boot(body)


def test_a_shutdown_while_it_waits_lets_every_waiting_call_go(boot):
    waiting: List[asyncio.Task] = []

    async def body(w, _slow, _http) -> None:
        waiting.append(asyncio.create_task(w.rt.supervisor.ensure("clock")))
        assert await still_waits(*waiting)
        await w.rt.stop()
        assert await asyncio.wait_for(waiting[0], 5) is None and w.rt._boot_activation.cancelled()
        assert w.rt.supervisor.state("clock") == "unknown"

    boot(body)


def test_a_folder_plugin_alone_is_ready_when_the_boot_returns(boot):
    async def body(w, _slow, _http) -> None:
        assert w.rt.supervisor.state("desk") == "idle" and w.rt._boot_activation is None and len(w.reports) == 1

    boot(body, catalog=False, local=True)
