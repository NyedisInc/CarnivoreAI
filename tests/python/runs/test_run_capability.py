
from __future__ import annotations

import asyncio
import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.core.runs.service import RunRefused
from src.core.runs.store import RunRecord
from src.plugins.host import runtime, state as owner_state
from src.plugins.host.run_capability import RunCapabilityError
from src.plugins.sdk import permission_registry
from src.plugins.sdk.context import CapabilityMissing, GrantRevoked
from src.plugins.sdk.definition import CplugDefinition
from src.plugins.sdk.manifest import parse_manifest

MANIFEST = {
    "schema": 1, "id": "demorun", "name_key": "cplug.demorun.name", "description_key": "cplug.demorun.description",
    "version": "1.0.0", "icon": "list", "author": "test", "min_app_version": "1.12.20", "tier": "builtin",
    "default_enabled": False, "surfaces": {}, "settings_schema": {"version": 1, "fields": {}},
    "permissions": {"app": ["sessions.run_hidden"]},
}


class _FakeService:

    def __init__(self) -> None:
        self.runs = {"run_other": self._row("run_other", "owner")}
        self.manager = SimpleNamespace(_registry=SimpleNamespace(get_session=lambda sid: None))

    @staticmethod
    def _row(run_id: str, starter: str) -> RunRecord:
        return RunRecord(id=run_id, started_by=starter, label=None, command="true", working_dir="/tmp", computer="here",
                         session_id="ses_00000001", tmux_name="carnivore_run-1", tmux_socket="x", started_at=1.0)

    async def start(self, *, command, working_dir, started_by, label=None):
        run = self._row(f"run_{len(self.runs)}", started_by)
        self.runs[run.id] = run
        return run

    async def get(self, run_id):
        if run_id not in self.runs:
            raise RunRefused(404, "unknown_run", "no such run")
        return self.runs[run_id]

    async def list(self, *, limit=100, started_by=None):
        return [r for r in self.runs.values() if started_by in (None, r.started_by)]

    def attachable(self, run):
        return False


@pytest.fixture
def host(tmp_path, monkeypatch):
    definition = CplugDefinition(manifest=parse_manifest(copy.deepcopy(MANIFEST)))
    monkeypatch.setattr(runtime, "_definitions", (definition,))
    h = runtime.Host(tmp_path, publish=lambda topic: None)
    return h, SimpleNamespace(run_service=_FakeService())


def _grant(h, perms) -> None:
    owner_state.update(h.state_dir, runtime.find("demorun").manifest, None,
                       lambda s: replace(s, enabled=True, grants=tuple(perms)))


def test_ctx_runs_is_absent_without_the_owner_grant(host):
    h, app_state = host
    _grant(h, [])
    assert "sessions.run_hidden" not in permission_registry.DEFAULT_GRANTED
    with pytest.raises(CapabilityMissing, match="sessions.run_hidden"):
        h.context("demorun", app_state=app_state).runs


def test_granted_runs_are_logged_as_the_plugin_and_scoped_to_it(host):
    h, app_state = host
    _grant(h, ["sessions.run_hidden"])
    runs = h.context("demorun", app_state=app_state).runs
    started = asyncio.run(runs.start("make deploy", "/tmp"))
    assert started["started_by"] == "plugin:demorun"
    assert [r["id"] for r in asyncio.run(runs.list())] == [started["id"]]
    with pytest.raises(RunCapabilityError, match="no such run"):
        asyncio.run(runs.get("run_other"))


def test_a_withdrawn_grant_refuses_the_next_call(host):
    h, app_state = host
    _grant(h, ["sessions.run_hidden"])
    runs = h.context("demorun", app_state=app_state).runs
    _grant(h, [])
    before = len(app_state.run_service.runs)
    with pytest.raises(GrantRevoked):
        asyncio.run(runs.start("make deploy", "/tmp"))
    assert len(app_state.run_service.runs) == before


def test_the_permission_is_high_and_declarable_by_a_sidecar():
    row = permission_registry.lookup("sessions.run_hidden")
    assert row is not None and row.risk == permission_registry.HIGH and row.declarable
    assert permission_registry.may_ask("sessions.run_hidden", permission_registry.TIER_CATALOG)
    assert "sessions.run_hidden" not in permission_registry.DEFAULT_GRANTED
