
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.api import provider_agy_routes as routes
from src.core.account_switch import agy_rotate
from src.core.agy import auto_capture, identity, install as agy_install, profile as agy_profile
from src.core.launch_profiles.store import LaunchProfileStore


@pytest.fixture(autouse=True)
def _disarm_after():
    yield
    auto_capture.disarm()


def _config(tmp_path: Path, profiles=None) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"launch_profiles": {"revision": 1, "profiles": profiles or []}}))
    return path


def test_the_profile_appears_when_agy_is_installed(tmp_path) -> None:
    path = _config(tmp_path)
    assert agy_profile.ensure_agy_profile(path, tmp_path / 'st', installed=True) is True
    seeded = LaunchProfileStore(path).list()
    assert [p.id for p in seeded] == ["agy-default"] and identity.is_agy_profile(seeded[0])
    assert seeded[0].label == "antigravity" and seeded[0].agent.resume == "agy --conversation {id}"
    assert agy_profile.ensure_agy_profile(path, tmp_path / 'st', installed=True) is False


def test_no_profile_when_agy_is_not_installed(tmp_path, monkeypatch) -> None:
    path = _config(tmp_path)
    assert agy_profile.ensure_agy_profile(path, tmp_path / 'st', installed=False) is False
    monkeypatch.setenv(agy_install.AGY_HOME_ENV, str(tmp_path / "no-agy"))
    assert agy_profile.agy_installed(lambda _n: "/bin/agy") is False
    assert LaunchProfileStore(path).list() == []


def test_an_owner_made_agy_profile_is_never_duplicated(tmp_path) -> None:
    mine = {"id": "my-agy", "harness": "custom", "label": "mine", "custom_command": {"script": 'agy "$@"'}, "agent": {"process": "agy", "rules": "agy"}}
    path = _config(tmp_path, [mine])
    assert agy_profile.ensure_agy_profile(path, tmp_path / 'st', installed=True) is False
    assert [p.id for p in LaunchProfileStore(path).list()] == ["my-agy"]


def test_capture_seeds_the_profile_and_the_refusal_names_it(tmp_path, monkeypatch) -> None:
    home = tmp_path / "gemini" / "antigravity-cli"
    home.mkdir(parents=True)
    (home.parent / "config").mkdir()
    monkeypatch.setenv(agy_install.AGY_HOME_ENV, str(home))
    path = _config(tmp_path)
    with pytest.raises(agy_rotate.CaptureError):
        agy_rotate.capture_account(path, state_dir=tmp_path / "state")
    assert identity.agy_profile_id(LaunchProfileStore(path).list()) == "agy-default"


def _fake_world(monkeypatch, tmp_path, *, existing=(), email="a@example.com", written_at=2000.0):
    from src.core.account_switch import store as switch_store
    from src.core.agy import accounts as agy_accounts, ledger as agy_ledger
    from src.core.provider_ledger import accounts_store

    rows = [type("A", (), {"id": i, "name": i, "provider": "antigravity"})() for i in existing]
    captured: list[str] = []
    monkeypatch.setattr(agy_ledger, "newest_state", lambda _sd, account_id=None: {"email": email, "written_at": written_at})
    monkeypatch.setattr(agy_ledger, "save_account_snapshot", lambda *a: None)
    monkeypatch.setattr(agy_accounts, "snapshot", lambda _aid: None)
    monkeypatch.setattr(accounts_store, "list_accounts", lambda _p: rows)
    monkeypatch.setattr(accounts_store, "upsert_account", lambda _p, acct: (rows.append(acct), captured.append(acct.id)))
    monkeypatch.setattr(switch_store, "set_active", lambda *a: None)
    monkeypatch.setattr(agy_install, "ensure_installed", lambda *a, **k: "current")
    monkeypatch.setattr(agy_profile, "ensure_agy_profile", lambda *a, **k: False)
    return captured


def test_an_armed_add_waits_for_a_fresh_new_email_then_disarms(tmp_path, monkeypatch) -> None:
    captured = _fake_world(monkeypatch, tmp_path, written_at=500.0)
    monkeypatch.setattr(auto_capture, "_armed_until", 0.0)
    assert auto_capture.capture_if_armed(tmp_path / "c.json", tmp_path) is None
    auto_capture.arm(now=1000.0)
    monkeypatch.setattr(auto_capture.time, "time", lambda: 1001.0)
    assert auto_capture.capture_if_armed(tmp_path / "c.json", tmp_path) is None and captured == []
    assert auto_capture.armed()
    _fake_world(monkeypatch, tmp_path, written_at=1500.0)
    assert auto_capture.capture_if_armed(tmp_path / "c.json", tmp_path) == "agy-a-example-com"
    assert not auto_capture.armed()


def test_an_existing_account_is_never_recaptured_unattended(tmp_path, monkeypatch) -> None:
    captured = _fake_world(monkeypatch, tmp_path, existing=["agy-a-example-com"], written_at=1500.0)
    auto_capture.arm(now=1000.0)
    monkeypatch.setattr(auto_capture.time, "time", lambda: 1001.0)
    assert auto_capture.capture_if_armed(tmp_path / "c.json", tmp_path) is None
    assert captured == [] and auto_capture.armed()


@pytest.mark.asyncio
async def test_zero_antigravity_rows_still_capture_through_the_ledger_hook(tmp_path, monkeypatch) -> None:
    from src.core.account_switch import ledger_hook
    from src.core.provider_ledger import poller_state

    captured = _fake_world(monkeypatch, tmp_path, written_at=1500.0)
    for name in ("profile_setup", "auto_switch", "auto_restart", "agy_rotate"):
        monkeypatch.setattr(getattr(ledger_hook, name), "after_pass", lambda *a, **k: _noop())
    monkeypatch.setattr(poller_state, "default_config_path", lambda: tmp_path / "c.json")
    monkeypatch.setattr(agy_rotate, "_state_dir", lambda: tmp_path)
    monkeypatch.setattr(auto_capture, "_armed_until", 0.0)
    auto_capture.arm(now=1000.0)
    monkeypatch.setattr(auto_capture.time, "time", lambda: 1001.0)
    await ledger_hook.after_ledger_pass(None, None)
    assert captured == ["agy-a-example-com"] and not auto_capture.armed()


async def _noop():
    return []


@pytest.mark.asyncio
async def test_the_poller_runs_the_capture_hook_while_armed_with_nothing_due(monkeypatch) -> None:
    from src.core.provider_ledger.poller_core import LedgerPoller

    ran = []

    async def fake_after_pass():
        ran.append(1)

    monkeypatch.setattr(auto_capture, "armed", lambda now=None: True)
    monkeypatch.setattr(auto_capture, "after_pass", fake_after_pass)
    from src.core.provider_ledger import poller_scan

    monkeypatch.setattr(poller_scan, "reconcile", lambda *a, **k: None)
    monkeypatch.setattr(poller_scan, "with_auto_default", lambda accounts, *a, **k: accounts)

    async def no_marks(*a, **k):
        return None

    monkeypatch.setattr(poller_scan, "mark_changed_signals", no_marks)
    poller = LedgerPoller(config_path=lambda: Path("/nonexistent/c.json"), list_accounts=lambda _p: [])
    assert await poller.run_pass() == [] and ran == [1]


def test_a_manual_capture_disarms_and_no_profile_changes_the_sentence(monkeypatch) -> None:
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.auth import require_auth

    monkeypatch.setattr(routes, "_config_path", lambda: "config.json")
    monkeypatch.setattr(routes.poller, "poll_soon", lambda account_id: None)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(username="alice")
    app.include_router(routes.router, prefix="/api/v1")
    client = TestClient(app)
    monkeypatch.setattr(agy_rotate, "capture_account", lambda path: (SimpleNamespace(id="agy-a", name="a"), True))
    auto_capture.arm()
    assert client.post("/api/v1/provider-ledger/agy/capture").status_code == 200 and not auto_capture.armed()

    def refuse(path):
        raise agy_rotate.CaptureError("no_identity")

    monkeypatch.setattr(agy_rotate, "capture_account", refuse)
    monkeypatch.setattr(routes.agy_identity, "agy_profile_id", lambda: None)
    body = client.post("/api/v1/provider-ledger/agy/capture").json()["detail"]
    assert "profile_id" not in body and "add an antigravity launch profile in settings" in body["detail"] and not auto_capture.armed()


def test_the_profile_is_seeded_once_and_a_deleted_one_stays_deleted(tmp_path) -> None:
    path = _config(tmp_path)
    state = tmp_path / "st"
    assert agy_profile.ensure_agy_profile(path, state, installed=True) is True
    LaunchProfileStore(path).delete("agy-default")
    assert agy_profile.ensure_agy_profile(path, state, installed=True) is False
    assert LaunchProfileStore(path).list() == []


def test_the_duplicate_check_runs_inside_the_write(tmp_path) -> None:
    from src.core.launch_profiles.store import AlreadyPresent

    path = _config(tmp_path)
    LaunchProfileStore(path).put(agy_profile.default_profile())
    with pytest.raises(AlreadyPresent):
        LaunchProfileStore(path).add_unless(agy_profile.default_profile(), identity.is_agy_profile)


def test_the_seeded_profile_launches_plain_agy(tmp_path) -> None:
    from src.config.agent_command import agent_command
    from src.config.agents import AgentsConfig

    command = agent_command("agy-default", agents=AgentsConfig(), resolve_state_dir=lambda: str(tmp_path), disable_alternate_screen=lambda: False,
                            profiles=[agy_profile.default_profile()], explicit=True)
    assert command.startswith("export AGY_CLI_OSC7501=on;")
    script = (tmp_path / "agent_wrapper_scripts" / "agy-default.zsh").read_text()
    assert 'agy "$@"' in script and "--resume" not in command


def test_the_boot_step_seeds_the_profile(tmp_path, monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from src.config import settings
    from src.core.boot import agy_boot

    home = tmp_path / "gemini" / "antigravity-cli"
    home.mkdir(parents=True)
    (home.parent / "config").mkdir()
    monkeypatch.setenv(agy_install.AGY_HOME_ENV, str(home))
    path = _config(tmp_path)
    monkeypatch.setattr(settings, "auth_config_file", str(path))
    monkeypatch.setattr(agy_install, "install", lambda *a, **k: "installed")

    async def run() -> None:
        app = SimpleNamespace(state=SimpleNamespace())
        agy_boot._start(SimpleNamespace(app=app, state_dir=lambda: tmp_path / "st"))
        await app.state.agy_boot_task

    asyncio.run(run())
    assert [p.id for p in LaunchProfileStore(path).list()] == ["agy-default"]


def test_the_window_lapses(monkeypatch) -> None:
    monkeypatch.setattr(auto_capture, "_armed_until", 0.0)
    auto_capture.arm(now=1000.0)
    assert auto_capture.armed(now=1000.0 + auto_capture.ARM_SECONDS - 1) and not auto_capture.armed(now=1000.0 + auto_capture.ARM_SECONDS + 1)


def test_the_route_refusal_names_the_profile_and_arms(monkeypatch) -> None:
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.auth import require_auth

    monkeypatch.setattr(auto_capture, "_armed_until", 0.0)
    monkeypatch.setattr(routes, "_config_path", lambda: "config.json")
    monkeypatch.setattr(routes.agy_identity, "agy_profile_id", lambda: "agy-default")

    def refuse(path):
        raise agy_rotate.CaptureError("no_identity")

    monkeypatch.setattr(agy_rotate, "capture_account", refuse)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(username="alice")
    app.include_router(routes.router, prefix="/api/v1")
    body = TestClient(app).post("/api/v1/provider-ledger/agy/capture").json()["detail"]
    assert body["code"] == "agy_no_identity" and body["profile_id"] == "agy-default" and auto_capture.armed()
