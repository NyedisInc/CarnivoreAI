
from __future__ import annotations

from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import provider_agy_routes as routes
from src.api.auth import require_auth
from src.core.account_switch import agy_rotate
from src.core.agy import auto_capture


@pytest.fixture(autouse=True)
def _disarm_after():
    yield
    auto_capture.disarm()


def _client(monkeypatch) -> TestClient:
    monkeypatch.setattr(routes, "_config_path", lambda: "config.json")
    monkeypatch.setattr(routes.poller, "poll_soon", lambda account_id: None)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: SimpleNamespace(username="alice")
    app.include_router(routes.router, prefix="/api/v1")
    return TestClient(app)


def test_the_capture_route_answers_the_account_it_made(monkeypatch) -> None:
    monkeypatch.setattr(agy_rotate, "capture_account", lambda path: (SimpleNamespace(id="agy-alice-example-com", name="alice@example.com"), True))
    response = _client(monkeypatch).post("/api/v1/provider-ledger/agy/capture")
    assert response.status_code == 200
    assert response.json() == {"account_id": "agy-alice-example-com", "name": "alice@example.com", "created": True}


def test_the_capture_route_names_why_it_refused(monkeypatch) -> None:
    def refuse(path):
        raise agy_rotate.CaptureError("no_live_login")

    monkeypatch.setattr(agy_rotate, "capture_account", refuse)
    response = _client(monkeypatch).post("/api/v1/provider-ledger/agy/capture")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "agy_no_live_login"


def test_capture_account_defaults_name_to_handle_without_domain(tmp_path, monkeypatch) -> None:
    from src.core.agy import accounts as agy_accounts, ledger as agy_ledger
    from src.core.account_switch import store as switch_store
    from src.core.provider_ledger import accounts_store

    monkeypatch.setattr(agy_ledger, "newest_state", lambda _sd: {"email": "bob@example.com"})
    monkeypatch.setattr(agy_accounts, "snapshot", lambda _aid: None)
    saved = []
    monkeypatch.setattr(accounts_store, "list_accounts", lambda _p: [])
    monkeypatch.setattr(accounts_store, "upsert_account", lambda _p, acct: saved.append(acct))
    monkeypatch.setattr(switch_store, "set_active", lambda _p, _prov, _aid: None)

    acct, created = agy_rotate.capture_account(tmp_path / "config.json", state_dir=tmp_path)
    assert created is True
    assert acct.id == "agy-bob-example-com"
    assert acct.name == "bob"
    assert saved and saved[0].name == "bob"


def _agy_world(tmp_path):
    home = tmp_path / "gemini" / "antigravity-cli"
    home.mkdir(parents=True)
    (home.parent / "config").mkdir()
    return home, home.parent / "config", tmp_path / "state"


def test_capture_without_a_bridge_installs_it_and_gives_the_guidance_refusal(tmp_path, monkeypatch) -> None:
    from src.core.agy import install as agy_install

    home, config, state = _agy_world(tmp_path)
    monkeypatch.setenv(agy_install.AGY_HOME_ENV, str(home))
    assert agy_install.needs_install(state, home, config) is True
    with pytest.raises(agy_rotate.CaptureError) as caught:
        agy_rotate.capture_account(tmp_path / "config.json", state_dir=state)
    assert caught.value.code == "no_identity"
    assert (state / "bin" / agy_install.SCRIPT_NAME).is_file()
    assert agy_install.needs_install(state, home, config) is False
    assert "open an antigravity session in carnivore" in routes._CAPTURE_SENTENCES["no_identity"]


def test_capture_with_a_state_file_succeeds(tmp_path, monkeypatch) -> None:
    from src.core.account_switch import store as switch_store
    from src.core.agy import accounts as agy_accounts, install as agy_install, ledger as agy_ledger
    from src.core.provider_ledger import accounts_store

    home, _config, state = _agy_world(tmp_path)
    monkeypatch.setenv(agy_install.AGY_HOME_ENV, str(home))
    monkeypatch.setattr(agy_ledger, "newest_state", lambda _sd: {"email": "carol@example.com"})
    monkeypatch.setattr(agy_ledger, "save_account_snapshot", lambda *a: None)
    monkeypatch.setattr(agy_accounts, "snapshot", lambda _aid: None)
    monkeypatch.setattr(accounts_store, "list_accounts", lambda _p: [])
    monkeypatch.setattr(accounts_store, "upsert_account", lambda _p, _a: None)
    monkeypatch.setattr(switch_store, "set_active", lambda *a: None)
    account, created = agy_rotate.capture_account(tmp_path / "config.json", state_dir=state)
    assert (account.id, created) == ("agy-carol-example-com", True)


def test_creating_an_agy_session_installs_the_bridge_when_missing(tmp_path, monkeypatch) -> None:
    from src.config import settings
    from src.core.agy import install as agy_install, launch

    home, config, state = _agy_world(tmp_path)
    monkeypatch.setenv(agy_install.AGY_HOME_ENV, str(home))
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: str(state))
    profile = {"id": "agy-main", "agent": {"process": "agy", "rules": "agy"}}
    assert "AGY_CLI_OSC7501" in launch.wrap_command(profile, "agy", None)
    assert agy_install.needs_install(state, home, config) is False
    assert launch.wrap_command({"id": "x", "agent": {"process": "zsh"}}, "zsh", None) == "zsh"


def test_an_owner_statusline_command_survives_ensure_installed(tmp_path) -> None:
    import json

    from src.core.agy import install as agy_install

    home, config, state = _agy_world(tmp_path)
    (home / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "my-own.sh"}}))
    agy_install.ensure_installed(state, home, config)
    assert json.loads((home / "settings.json").read_text())["statusLine"]["command"] == "my-own.sh"


def test_a_removed_statusline_is_repaired(tmp_path) -> None:
    import json

    from src.core.agy import install as agy_install

    home, config, state = _agy_world(tmp_path)
    agy_install.ensure_installed(state, home, config)
    assert agy_install.needs_install(state, home, config) is False
    (home / "settings.json").write_text(json.dumps({"verbosity": "medium"}))
    assert agy_install.needs_install(state, home, config) is True
    agy_install.ensure_installed(state, home, config)
    assert agy_install.SCRIPT_NAME in json.loads((home / "settings.json").read_text())["statusLine"]["command"]


def test_a_foreign_plugin_folder_or_no_config_dir_never_loops(tmp_path, monkeypatch) -> None:
    from src.core.agy import install as agy_install

    home, config, state = _agy_world(tmp_path)
    agy_install.ensure_installed(state, home, config)
    (config / "plugins" / agy_install.PLUGIN_NAME / "plugin.json").unlink()
    assert agy_install.needs_install(state, home, config) is False
    assert agy_install.needs_install(state, home, tmp_path / "no-config") is False
    monkeypatch.setattr(agy_install, "install", lambda *a: pytest.fail("reinstalled for nothing"))
    assert agy_install.ensure_installed(state, home, config) == "current"


def test_an_owner_statusline_gets_its_own_refusal(tmp_path, monkeypatch) -> None:
    import json

    from src.core.agy import install as agy_install

    home, _config, state = _agy_world(tmp_path)
    monkeypatch.setenv(agy_install.AGY_HOME_ENV, str(home))
    (home / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "my-own.sh"}}))
    with pytest.raises(agy_rotate.CaptureError) as caught:
        agy_rotate.capture_account(tmp_path / "config.json", state_dir=state)
    assert caught.value.code == "owner_statusline"
    assert "owner_statusline" in routes._CAPTURE_SENTENCES
