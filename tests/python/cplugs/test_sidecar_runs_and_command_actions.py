
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth import require_auth
from src.core.runs import ended, watch
from src.core.runs.service import RunRefused
from src.core.runs.store import EXITED, RunRecord
from src.plugins.host import sidecar_task_manager_routes as routes_mod
from src.plugins.host.peer_refusal import refuse_peer_token_writes
from src.plugins.host.sidecar_runs import RUN_STATE, SidecarRuns
from src.plugins.host.sidecar_task_manager import SidecarTaskManager, parse_command_answer
from src.plugins.runtime import guards
from src.plugins.runtime.dispatch import HostDispatcher, HostServices, PluginContext
from src.plugins.runtime.owner_tokens import OwnerTokens
from tests.python.cplugs.test_sidecar_task_manager_hooks import PLUGIN, SLOTS, ExampleProcess, definition, load_example


def _ctx(tier: str = "local", granted: Tuple[str, ...] = ("sessions.run_hidden",)) -> PluginContext:
    return PluginContext(plugin_id=PLUGIN, install_key="uuid-1", data_dir=Path("/nonexistent"), granted=frozenset(granted), tier=tier)


class FakeRunService:

    def __init__(self) -> None:
        self.started: List[Dict[str, Any]] = []
        self.records: Dict[str, RunRecord] = {}

    async def get(self, run_id: str) -> RunRecord:
        if run_id not in self.records:
            raise RunRefused(404, "unknown_run", "no such run")
        return self.records[run_id]

    async def start(self, *, command: str, working_dir: str, started_by: str, label: Any = None) -> RunRecord:
        self.started.append({"command": command, "working_dir": working_dir, "started_by": started_by, "label": label})
        record = RunRecord(id=f"run_{len(self.started):012x}", started_by=started_by, label=label, command=command, working_dir=working_dir,
                           computer="here", session_id="ses_run", tmux_name="carnivore_run-x", tmux_socket="test", started_at=1.0)
        self.records[record.id] = record
        return record


@pytest.fixture
def run_service(monkeypatch) -> FakeRunService:
    from src.plugins.host import run_capability  # noqa: PLC0415

    monkeypatch.setattr(run_capability.Runs, "_shape", lambda self, service, run: {**run.to_dict(), "attachable": True})
    return FakeRunService()


def _runs(service: FakeRunService, delivered: List[Tuple[str, str, Dict[str, Any]]], loop: Any) -> SidecarRuns:
    async def deliver(pid: str, family: str, seq: int, payload: Any) -> bool:
        delivered.append((pid, family, payload))
        return True
    return SidecarRuns(SimpleNamespace(run_service=service), lambda pid: ("panel",) if pid == PLUGIN else (), deliver, loop)


def _dispatch(runs: SidecarRuns, ctx: PluginContext, method: str, params: Dict[str, Any]) -> Any:
    dispatcher = HostDispatcher(HostServices(activity=lambda row: None, runs=runs.call), OwnerTokens())
    return asyncio.run(dispatcher.handle(ctx, method, params))


def test_runs_need_the_grant(run_service):
    with pytest.raises(guards.Refused) as refused:
        _dispatch(_runs(run_service, [], None), _ctx(granted=()), "runs.start", {"command": "x", "working_dir": "/"})
    assert refused.value.code == "not_granted" and run_service.started == []


def test_a_catalog_plugin_may_not_run(run_service):
    with pytest.raises(guards.Refused) as refused:
        _dispatch(_runs(run_service, [], None), _ctx(tier="catalog"), "runs.start", {"command": "x", "working_dir": "/"})
    assert refused.value.code == "permission_denied" and run_service.started == []


def test_a_start_naming_a_view_becomes_its_terminal_block(run_service):
    runs = _runs(run_service, [], None)
    answer = _dispatch(runs, _ctx(), "runs.start", {"command": "echo hi", "working_dir": "/", "view": "panel"})
    assert run_service.started[0]["started_by"] == f"plugin:{PLUGIN}"
    assert runs.view_run(PLUGIN, "panel") == answer["run"]["id"] and "session_id" not in answer["run"]
    with pytest.raises(guards.Refused, match="declared views"):
        _dispatch(runs, _ctx(), "runs.start", {"command": "echo hi", "working_dir": "/", "view": "nope"})
    runs.forget(PLUGIN)
    assert runs.view_run(PLUGIN, "panel") is None


def test_runs_show_points_the_view_at_one_of_its_own_runs(run_service, monkeypatch):
    from src.core import resource_push  # noqa: PLC0415
    told: List[str] = []
    monkeypatch.setattr(resource_push, "notify", lambda topic, *a, **k: told.append(topic))
    runs = _runs(run_service, [], None)
    first = _dispatch(runs, _ctx(), "runs.start", {"command": "echo 1", "working_dir": "/", "view": "panel"})["run"]["id"]
    second = _dispatch(runs, _ctx(), "runs.start", {"command": "echo 2", "working_dir": "/", "view": "panel"})["run"]["id"]
    assert runs.view_run(PLUGIN, "panel") == second
    _dispatch(runs, _ctx(), "runs.show", {"run_id": first, "view": "panel"})
    assert runs.view_run(PLUGIN, "panel") == first and told == ["runs"]
    run_service.records["run_foreign"] = _foreign_run("run_foreign")
    with pytest.raises(guards.Refused) as refused:
        _dispatch(runs, _ctx(), "runs.show", {"run_id": "run_foreign", "view": "panel"})
    assert refused.value.code == "not_found" and runs.view_run(PLUGIN, "panel") == first
    with pytest.raises(guards.Refused, match="declared views"):
        _dispatch(runs, _ctx(), "runs.show", {"run_id": first, "view": "nope"})
    _dispatch(runs, _ctx(), "runs.show", {"run_id": None, "view": "panel"})
    assert runs.view_run(PLUGIN, "panel") is None and told == ["runs", "runs"]


def _foreign_run(run_id: str) -> RunRecord:
    return RunRecord(id=run_id, started_by="owner", label=None, command="x", working_dir="/", computer="here", session_id=None,
                     tmux_name=None, tmux_socket=None, started_at=1.0)


def test_a_run_end_is_pushed_once_to_its_plugin_with_its_view(run_service):
    async def scenario() -> List[Tuple[str, str, Dict[str, Any]]]:
        delivered: List[Tuple[str, str, Dict[str, Any]]] = []
        runs = _runs(run_service, delivered, asyncio.get_running_loop())
        started = (await runs.call(_ctx(), "start", {"command": "echo hi", "working_dir": "/", "view": "panel"}))["run"]
        done = RunRecord(id=started["id"], started_by=f"plugin:{PLUGIN}", label=None, command="echo hi", working_dir="/", computer="here",
                         session_id=None, tmux_name=None, tmux_socket=None, started_at=1.0, ended_at=2.0, exit_code=3, outcome=EXITED)
        runs.run_ended(done)
        runs.run_ended(done)
        for _ in range(5):
            await asyncio.sleep(0)
        return delivered
    delivered = asyncio.run(scenario())
    assert delivered == [(PLUGIN, RUN_STATE, {"run_id": "run_000000000001", "outcome": EXITED, "exit_code": 3, "view": "panel"})]


def test_the_run_watcher_tells_the_end_listeners(tmp_path):
    record = RunRecord(id="run_000000000009", started_by="owner", label=None, command="x", working_dir="/", computer="here", session_id=None,
                       tmux_name=None, tmux_socket=None, started_at=1.0, ended_at=2.0, exit_code=None, outcome="gone")
    service = SimpleNamespace(state_dir=tmp_path, store=SimpleNamespace(finish=lambda run_id, **kw: record))
    heard: List[str] = []
    ended.listen("test", lambda run: heard.append(run.id))
    try:
        asyncio.run(watch.finish(service, record, tail="last lines"))
    finally:
        ended.unlisten("test")
    assert heard == [record.id]


@pytest.fixture
def click(monkeypatch, run_service):
    proc = ExampleProcess(load_example(monkeypatch).plugin)
    proc.spec = SimpleNamespace(ctx=_ctx())
    hooks = SidecarTaskManager(lambda pid: proc, None, lambda: None)
    hooks.started(definition(), frozenset({"taskmanager.hooks"}), SLOTS)
    live = SimpleNamespace(task_manager=hooks, supervisor=SimpleNamespace(process=lambda pid: proc), runs=_runs(run_service, [], None))
    app = FastAPI()
    app.state.run_service = run_service
    app.include_router(routes_mod.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: None
    app.dependency_overrides[refuse_peer_token_writes] = lambda: None
    host = SimpleNamespace(sidecar_runtime=lambda: live, enabled=lambda pid: True)
    monkeypatch.setattr(routes_mod.runtime, "host_for", lambda app_: host)

    async def get(self, run_id: str) -> Dict[str, Any]:
        return {"id": run_id, "session_id": "ses_run"}
    monkeypatch.setattr(routes_mod.Runs, "get", get)

    def set_tier(tier: str) -> None:
        proc.spec = SimpleNamespace(ctx=_ctx(tier=tier))
    yield TestClient(app), run_service, set_tier
    hooks.stopped(PLUGIN)


def _post(client: TestClient, text: str) -> Any:
    return client.post("/api/v1/cplug-owner/command-action", json={"cplug_id": PLUGIN, "action": "run", "text": text})


def test_a_click_runs_only_the_command_the_plugin_returns(click):
    client, service, _ = click
    answer = _post(client, "tmhooks greet")
    assert answer.status_code == 200, answer.text
    assert [s["command"] for s in service.started] == ["echo hello from tmhooks"]
    assert service.started[0]["started_by"] == f"plugin:{PLUGIN}" and answer.json()["run"]["session_id"] == "ses_run"


def test_a_click_the_action_does_not_claim_is_refused(click):
    client, service, _ = click
    assert _post(client, "rm -rf ~").json()["detail"]["code"] == "not_claimed" and service.started == []


def test_a_notice_runs_nothing(click):
    client, service, _ = click
    body = _post(client, "tmhooks other").json()
    assert body == {"run": None, "notice": "tmhooks does not know that command", "open": None} and service.started == []


def test_a_catalog_plugin_click_may_not_run(click):
    client, service, set_tier = click
    set_tier("catalog")
    answer = _post(client, "tmhooks greet")
    assert answer.status_code == 403 and service.started == []


def test_the_action_list_names_the_plugin_and_its_matcher(click):
    client, _, _ = click
    actions = client.get("/api/v1/cplug-owner/command-actions").json()["actions"]
    assert actions == [{"cplug_id": PLUGIN, "name": "task manager hooks example", "unverified": True, "id": "run", "label": "run here",
                        "starts_with": ["tmhooks "], "contains": []}]


def test_an_answer_may_ask_the_page_to_open_the_plugins_tab():
    assert parse_command_answer({"notice": "started", "open": "tab"}) == {"notice": "started", "open": "tab"}
    for bad in ("window", "", None, True, ["tab"]):
        if bad is None:
            assert "open" not in parse_command_answer({"notice": "x", "open": None})
            continue
        with pytest.raises(ValueError, match="bad_command_answer"):
            parse_command_answer({"notice": "x", "open": bad})


def test_the_click_route_passes_open_through(click, monkeypatch):
    client, service, _ = click

    async def ask(proc, cplug_id, params):
        return {"notice": "started", "open": "tab"}
    monkeypatch.setattr(routes_mod, "_ask", ask)
    body = _post(client, "tmhooks greet").json()
    assert body == {"run": None, "notice": "started", "open": "tab"} and service.started == []
