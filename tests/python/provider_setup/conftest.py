
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import session_crud_routes
from src.api.auth import require_auth
from src.api.provider_setup import routes
from src.config import settings
from src.core.attention import agy_conversation
from src.core.agy import accounts as agy_accounts, auto_capture, ledger as agy_ledger, login_swap
from src.core.claude_resume_argv import ProcessRow
from src.core.launch_profiles import codex_setup
from src.core.provider_ledger import keychain as keychain_reader
from src.core.provider_ledger import default_login, login_kind, poller
from src.core.provider_setup import installers, terminal_state
from src.core.provider_setup.attempts import BOOK
from src.core.session_delivery.typed_watch import TYPED
from src.core.sessions.sidecars import AttachmentSidecars

BASE = "/api/v1/provider-ledger/setup"


class Backend:

    pid = 4242

    def __init__(self) -> None:
        self.alive, self.typed = True, []

    def is_alive(self) -> bool:
        return self.alive

    async def write(self, data: bytes) -> None:
        self.typed.append(data.decode())


class Manager:

    def __init__(self) -> None:
        self._sidecars = AttachmentSidecars()
        self._registry = SimpleNamespace(sessions={}, backends={})

    async def create_session(self, **kwargs: Any) -> Any:
        row = SimpleNamespace(id=kwargs["session_id"], tmux_session=f"carnivore_{kwargs['project_name']}", asked=kwargs)
        self._registry.sessions[row.id], self._registry.backends[row.id] = row, Backend()
        return row

    def get_session(self, sid: str) -> Any:
        return self._registry.sessions.get(sid)


def fake_security(items: dict, denied: dict) -> SimpleNamespace:
    def run(argv: list, **_k: Any) -> Any:
        assert argv[:2] == ["security", "find-generic-password"]
        item = (argv[argv.index("-s") + 1], argv[argv.index("-a") + 1] if "-a" in argv else None)
        if denied.get(item) == "timeout":
            raise subprocess.TimeoutExpired("security", 5.0)
        status = denied.get(item) or (44 if items.get(item) is None else 0)
        return SimpleNamespace(returncode=status, stdout="" if status else items[item] + "\n", stderr="")

    return SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)


def forget() -> None:
    BOOK.rows.clear()
    BOOK.folder = None
    TYPED._typed.clear()


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home, keychain, denied = tmp_path / "home", {}, {}
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    def write(service: str, blob: str, *, account: str, update: bool, plain: bool = False) -> None:
        assert update == (keychain.get((service, account)) is not None), "an item that is there is updated, never made a second time"
        keychain[(service, account)] = blob

    monkeypatch.setattr(keychain_reader, "subprocess", fake_security(keychain, denied))
    monkeypatch.setattr(agy_accounts.keychain_write, "write_item", write)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"config_version": 7, "provider_accounts": {"accounts": []}, "launch_profiles": {"revision": 1, "profiles": []}}))
    manager, present, closed = Manager(), set(), []
    for name, row in installers.INSTALLERS.items():
        find = lambda name=name: "/x/cli" if name in present else None  # noqa: E731
        monkeypatch.setitem(installers.INSTALLERS, name, installers.Installer(row.provider, row.label, row.page, row.command, find))
    monkeypatch.setattr(settings, "auth_config_file", str(config))
    monkeypatch.setattr(type(settings), "get_state_dir", lambda _self: tmp_path)
    monkeypatch.setattr(codex_setup, "recommended_codex_install_command", lambda **_k: "brew install --cask codex")
    monkeypatch.setattr(codex_setup, "start_install_watcher", lambda *_a: None)
    monkeypatch.setattr(login_kind, "stamp_login_session", lambda *_a: None)
    monkeypatch.setattr(default_login, "login_identity", lambda _p: None)
    monkeypatch.setattr(default_login, "codex_login_id", lambda _h: None)
    monkeypatch.setattr(poller, "snapshot", lambda: SimpleNamespace(accounts=[]))
    monkeypatch.setattr(poller, "poll_soon", lambda _id: None)
    monkeypatch.setattr(agy_ledger, "newest_state", lambda _sd: None)
    monkeypatch.setattr(terminal_state, "read_process_group", lambda _pid: (4242, 9999))
    monkeypatch.setattr(terminal_state, "list_process_table", lambda: [ProcessRow(4242, 1, "-zsh"), ProcessRow(5001, 4242, "/x/agy")])
    monkeypatch.setattr(login_swap, "list_process_table", lambda: terminal_state.list_process_table())
    monkeypatch.setattr(agy_conversation, "open_file_path", lambda _pid, _fd: None)

    async def destroy(_request: Any, session_id: str) -> None:
        closed.append(session_id)
        manager._registry.backends[session_id].alive = False

    monkeypatch.setattr(session_crud_routes, "destroy_session", destroy)
    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "test"
    app.include_router(routes.router, prefix="/api/v1")
    app.state.session_manager = manager
    forget()
    yield SimpleNamespace(
        client=TestClient(app), manager=manager, present=present, closed=closed, config=config, patch=monkeypatch, home=home, keychain=keychain, denied=denied,
        state_dir=tmp_path,
    )
    forget()
    auto_capture.disarm()
