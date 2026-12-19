
from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import codex_helpers_routes, provider_ledger_routes
from src.api.auth import require_auth
from src.config import settings
from src.config.launch_profiles import LaunchProfile
from src.core.launch_profiles import codex_setup, installed
from src.core.launch_profiles.store import LaunchProfileStore
from src.core.sessions import codex_update
from src.core.sessions.sidecars import AttachmentSidecars


def _make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho codex-cli 0.174.0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _seed_config(tmp_path: Path, profiles: list[dict] | None = None) -> Path:
    cfg = tmp_path / "config.json"
    doc = {
        "config_version": 7,
        "provider_accounts": {"accounts": []},
        "launch_profiles": {"revision": 1, "profiles": profiles or []},
    }
    cfg.write_text(json.dumps(doc), encoding="utf-8")
    return cfg


def test_nvm_and_version_manager_codex_detection(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    v20 = _make_executable(home / ".nvm/versions/node/v20.11.0/bin/codex")
    v22 = _make_executable(home / ".nvm/versions/node/v22.22.0/bin/codex")
    v9 = _make_executable(home / ".nvm/versions/node/v9.0.0/bin/codex")

    found = codex_update.find_installed_codex(which=lambda _n: None, home=home)
    assert found == str(v22)

    alias = home / ".nvm/alias/default"
    alias.parent.mkdir(parents=True, exist_ok=True)
    alias.write_text("20\n", encoding="utf-8")
    assert codex_update.find_installed_codex(which=lambda _n: None, home=home) == str(v20)
    assert str(v9) in codex_update.codex_install_candidates(home=home)

    monkeypatch.setattr(installed, "find_installed_codex", lambda: str(v22))
    assert installed.harness_installed("codex") is True
    assert str(v22.parent) in installed.path_with_install_dirs("/usr/bin:/bin").split(os.pathsep)


def test_recommended_install_command(monkeypatch) -> None:
    monkeypatch.setattr(codex_setup, "_NPM_CANDIDATES", ())
    assert codex_setup.recommended_codex_install_command(which=lambda n: "/opt/homebrew/bin/brew" if n == "brew" else None, platform="darwin") == codex_setup.BREW_INSTALL_COMMAND
    assert codex_setup.recommended_codex_install_command(which=lambda n: "/usr/bin/npm" if n == "npm" else None, platform="linux") == codex_setup.NPM_INSTALL_COMMAND
    assert codex_setup.recommended_codex_install_command(which=lambda _n: None, platform="linux") == codex_setup.SCRIPT_INSTALL_COMMAND


def test_ensure_codex_profiles_creates_basic_and_yolo_and_is_idempotent(tmp_path: Path) -> None:
    cfg = _seed_config(tmp_path)

    missing = codex_setup.ensure_codex_profiles(cfg, finder=lambda: None)
    assert missing.installed is False
    assert missing.profiles_ready is False
    assert missing.created == ()
    assert LaunchProfileStore(cfg).list() == []

    first = codex_setup.ensure_codex_profiles(cfg, finder=lambda: "/Users/a/.nvm/versions/node/v22.22.0/bin/codex")
    assert first.installed is True
    assert first.profiles_ready is True
    assert first.basic_profile_id == "codex-default"
    assert first.yolo_profile_id == "codex-yolo"
    assert set(first.created) == {"codex-default", "codex-yolo"}

    stored = {p.id: p for p in LaunchProfileStore(cfg).list()}
    assert stored["codex-default"].permissions == "harness_default"
    assert stored["codex-default"].default is True
    assert stored["codex-yolo"].permissions == "skip_all"
    assert stored["codex-yolo"].default is False

    second = codex_setup.ensure_codex_profiles(cfg, finder=lambda: "/Users/a/.nvm/versions/node/v22.22.0/bin/codex")
    assert second.created == ()
    assert second.profiles_ready is True
    assert len(LaunchProfileStore(cfg).list()) == 2


def test_ensure_codex_profiles_respects_existing_custom_ids(tmp_path: Path) -> None:
    p_basic = LaunchProfile(id="codex-yolo", harness="codex", label="my codex", default=True, permissions="harness_default")
    p_yolo = LaunchProfile(id="codex-yolo-2", harness="codex", label="codex yolo", default=False, permissions="skip_all")
    cfg = _seed_config(tmp_path, [p_basic.model_dump(mode="json"), p_yolo.model_dump(mode="json")])

    res = codex_setup.ensure_codex_profiles(cfg, finder=lambda: "/opt/homebrew/bin/codex")
    assert res.created == ()
    assert res.profiles_ready is True
    assert res.basic_profile_id == "codex-yolo"
    assert res.yolo_profile_id == "codex-yolo-2"


def test_codex_setup_and_install_routes_and_watcher(tmp_path: Path, monkeypatch) -> None:
    cfg = _seed_config(tmp_path)
    monkeypatch.setattr(settings, "auth_config_file", str(cfg))
    monkeypatch.setattr(codex_setup, "find_installed_codex", lambda: None)
    monkeypatch.setattr(codex_setup, "recommended_codex_install_command", lambda **_kw: "brew install --cask codex")

    sidecars = AttachmentSidecars()
    sessions: dict[str, SimpleNamespace] = {}

    async def fake_create_session(**kwargs):
        sid = kwargs["session_id"]
        row = SimpleNamespace(id=sid, tmux_session=f"carnivore_{sid}")
        sessions[sid] = row
        return row

    fake_manager = SimpleNamespace(
        _sidecars=sidecars,
        _registry=SimpleNamespace(get_session=lambda sid: sessions.get(sid)),
        create_session=AsyncMock(side_effect=fake_create_session),
        _writable_datastore_connection=lambda: None,
    )
    started_watchers: list[str] = []
    monkeypatch.setattr(codex_setup, "start_install_watcher", lambda sid, _c, _m: started_watchers.append(sid))

    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "test"
    app.include_router(codex_helpers_routes.router, prefix="/api/v1")
    app.include_router(provider_ledger_routes.router, prefix="/api/v1")
    app.state.session_manager = fake_manager
    client = TestClient(app)

    r_setup = client.get("/api/v1/agents/codex/setup")
    assert r_setup.status_code == 200
    body = r_setup.json()
    assert body["installed"] is False
    assert body["install_command"] == "brew install --cask codex"
    assert body["profiles_ready"] is False

    r_install = client.post("/api/v1/agents/codex/install")
    assert r_install.status_code == 200
    inst = r_install.json()
    assert inst["already_installed"] is False
    assert inst["session_id"].startswith("ses_")
    assert inst["command"] == "brew install --cask codex"
    assert sidecars.install_session_for(codex_setup.CODEX_INSTALL_KIND) == inst["session_id"]
    assert sidecars.take_pending_install(inst["session_id"]) == codex_setup.CODEX_INSTALL_KIND
    assert started_watchers == [inst["session_id"]]

    r_dup = client.post("/api/v1/agents/codex/install")
    assert r_dup.status_code == 409
    assert r_dup.json()["detail"]["code"] == "codex_install_in_progress"
    assert r_dup.json()["detail"]["session_id"] == inst["session_id"]

    raised_alerts: list[dict] = []
    monkeypatch.setattr(
        codex_setup.alert_service,
        "raise_alert",
        lambda key, **kw: raised_alerts.append({"key": key, **kw}),
    )
    probes = iter([None, "/opt/homebrew/bin/codex"])
    ok = asyncio.run(
        codex_setup.watch_codex_install(
            inst["session_id"],
            cfg,
            fake_manager,
            finder=lambda: next(probes, "/opt/homebrew/bin/codex"),
            poll_seconds=0.01,
            max_seconds=2.0,
        )
    )
    assert ok is True
    assert raised_alerts and raised_alerts[0]["title_key"] == codex_setup.INSTALL_READY_TITLE_KEY
    assert {p.id for p in LaunchProfileStore(cfg).list()} >= {"codex-default", "codex-yolo"}

    monkeypatch.setattr(codex_setup, "find_installed_codex", lambda: "/opt/homebrew/bin/codex")
    r_profiles = client.post("/api/v1/agents/codex/setup-profiles")
    assert r_profiles.status_code == 200
    assert r_profiles.json()["profiles_ready"] is True


def test_adding_codex_account_auto_sets_up_launch_profiles(tmp_path: Path, monkeypatch) -> None:
    cfg = _seed_config(tmp_path)
    monkeypatch.setattr(settings, "auth_config_file", str(cfg))
    monkeypatch.setattr(codex_setup, "find_installed_codex", lambda: "/opt/homebrew/bin/codex")
    monkeypatch.setattr(provider_ledger_routes.poller, "poll_soon", lambda _aid: None)

    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "test"
    app.include_router(provider_ledger_routes.router, prefix="/api/v1")
    client = TestClient(app)

    resp = client.put(
        "/api/v1/provider-ledger/accounts/openai-main",
        json={"name": "OpenAI Main", "provider": "codex", "managed": False, "codex_home": "~/.codex"},
    )
    assert resp.status_code == 200
    profiles = {p.id: p for p in LaunchProfileStore(cfg).list()}
    assert "codex-default" in profiles
    assert "codex-yolo" in profiles
    assert profiles["codex-yolo"].permissions == "skip_all"
