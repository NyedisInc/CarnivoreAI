
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from src.api import provider_agy_routes, provider_ledger_routes, session_crud_routes
from src.config import settings
from src.core.agy import auto_capture, ledger as agy_ledger
from src.core.claude_config.accounts_folder_cache import accounts_root
from src.core.claude_resume_argv import ProcessRow
from src.core.provider_ledger import default_login, login_kind
from src.core.provider_setup import agy_login, agy_start, install_flush, installers, terminal_state
from src.core.provider_setup.attempts import BOOK, Attempt
from src.core.session_project_binding import UNMINTABLE_MANAGED, unmintable_reason

from .conftest import BASE


@pytest.mark.parametrize("provider", ["claude", "codex", "antigravity"])
def test_install_opens_one_terminal_types_the_server_command_and_moves_on(bench, provider: str) -> None:
    first = bench.client.post(f"{BASE}/{provider}/install", json={"command": "echo owned"}).json()
    assert (first["next"], first["reason"]) == ("wait_install", "install_running")
    again = bench.client.post(f"{BASE}/{provider}/install").json()
    assert again["session_id"] == first["session_id"] and len(bench.manager._registry.sessions) == 1

    outcome = asyncio.run(install_flush.type_install_command(
        first["session_id"], bench.manager._sidecars, bench.manager._registry.backends, attempts=1, delay_seconds=0))
    typed = bench.manager._registry.backends[first["session_id"]].typed
    assert outcome == "issued" and typed == [installers.INSTALLERS[provider].command() + "\n"] and "owned" not in typed[0]

    bench.present.add(provider)
    after = bench.client.get(f"{BASE}/{provider}").json()
    assert after["installed"] == "yes" and after["next"] == "sign_in"


def test_an_install_that_ended_empty_is_closed_and_started_again(bench) -> None:
    first = bench.client.post(f"{BASE}/claude/install").json()["session_id"]
    bench.manager._registry.backends[first].alive = False
    BOOK.of("claude").install.ended_since = 1.0
    assert bench.client.get(f"{BASE}/claude").json()["reason"] == "install_ended"
    second = bench.client.post(f"{BASE}/claude/install").json()
    assert second["next"] == "wait_install" and second["session_id"] != first


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_sign_in_wraps_the_managed_login_and_returns_the_running_one(bench, provider: str) -> None:
    bench.present.add(provider)
    row = {"id": "work", "name": "work", "provider": provider, "managed": False, "claude_config_dir": "/p/w", "codex_home": "/p/w"}
    bench.config.write_text(json.dumps({"provider_accounts": {"accounts": [row]}}))
    opened = []

    async def login(account_id: str, _request: Any) -> Any:
        if opened:
            raise HTTPException(409, {"code": "login_in_progress", "session_id": opened[0]})
        session = await bench.manager.create_session(session_id="ses_login", project_name="login_work")
        opened.append(session.id)
        return SimpleNamespace(session_id=session.id)

    bench.patch.setattr(provider_ledger_routes, "start_provider_account_login", login)
    body = bench.client.post(f"{BASE}/{provider}/sign-in", json={"account_id": "work"}).json()
    assert (body["next"], body["session_id"], body["account_name"]) == ("wait_sign_in", "ses_login", "work")
    BOOK.rows.clear()
    again = bench.client.post(f"{BASE}/{provider}/sign-in", json={"account_id": "work"}).json()
    assert again["session_id"] == "ses_login" and opened == ["ses_login"]


def test_antigravity_sign_in_prepares_agy_arms_the_add_and_finish_disarms(bench) -> None:
    bench.present.add("antigravity")
    asked = []

    async def create(_request: Any, body: Any) -> Any:
        asked.append((body.agent_type, body.working_dir))
        assert Path(body.working_dir).is_dir(), "the folder is there before the pane starts in it"
        return await bench.manager.create_session(session_id="ses_agy", project_name="agy")

    bench.patch.setattr(session_crud_routes, "create_session", create)
    bench.patch.setattr(agy_start, "prepare", lambda *_a: "agy-default")
    body = bench.client.post(f"{BASE}/antigravity/sign-in", json={}).json()
    assert (body["next"], body["session_id"]) == ("wait_sign_in", "ses_agy")
    assert [agent for agent, _folder in asked] == ["agy-default"] and auto_capture.armed()
    bench.patch.setattr(terminal_state, "list_process_table", lambda: [ProcessRow(4242, 1, "-zsh"), ProcessRow(5001, 4242, "/x/agy")])
    assert bench.client.post(f"{BASE}/antigravity/finish").json()["reason"] == "sign_in_needed"
    assert bench.closed == ["ses_agy"] and not auto_capture.armed()


def test_every_antigravity_sign_in_shares_one_folder_that_is_never_a_project(bench) -> None:
    bench.present.add("antigravity")
    folders, stamped = [], []

    async def create(_request: Any, body: Any) -> Any:
        folders.append(body.working_dir)
        return await bench.manager.create_session(session_id=f"ses_{len(folders)}", project_name=f"agy{len(folders)}")

    bench.patch.setattr(session_crud_routes, "create_session", create)
    bench.patch.setattr(agy_start, "prepare", lambda *_a: "agy-default")
    bench.patch.setattr(login_kind, "stamp_login_session", lambda _manager, session_id: stamped.append(session_id))
    for _ in range(2):
        bench.client.post(f"{BASE}/antigravity/sign-in", json={})
        bench.client.post(f"{BASE}/antigravity/finish")
    assert len(folders) == 2 and len(set(folders)) == 1 and folders[0]
    assert unmintable_reason(folders[0]) == UNMINTABLE_MANAGED
    assert Path(folders[0]) != accounts_root(), "an agent never works in the folder that holds the other logins"
    assert stamped == ["ses_1", "ses_2"], "a closed sign-in pane does not list as an agent to reopen"


def _signed_in_own_terminal(bench: Any) -> None:
    bench.present.add("antigravity")
    bench.client.get(f"{BASE}/antigravity")
    bench.patch.setattr(agy_ledger, "newest_state", lambda _sd: {"email": "jo@example.com", "written_at": time.time()})
    bench.patch.setattr(agy_login, "shown_in", lambda *_a, **_k: agy_login.AgyLogin("jo@example.com", "agy-jo-example-com", time.time()))
    BOOK.of("antigravity").sign_in = Attempt("ses_agy", time.time(), found_id="agy-jo-example-com")
    BOOK.of("antigravity").held = bench.keychain[("gemini", "antigravity-unified")] = "blob"


def test_a_signed_in_antigravity_is_added_and_its_session_kept(bench) -> None:
    _signed_in_own_terminal(bench)
    captures = []

    async def capture(*_a: Any, **_k: Any) -> dict:
        captures.append(1)
        row = {"id": "agy-jo-example-com", "name": "jo", "provider": "antigravity"}
        bench.config.write_text(json.dumps({"provider_accounts": {"accounts": [row]}}))
        return {"account_id": row["id"], "name": "jo", "created": True}

    bench.patch.setattr(provider_agy_routes, "capture_login", capture)
    body = bench.client.post(f"{BASE}/antigravity/add").json()
    assert (body["next"], body["account_name"]) == ("done", "jo")
    BOOK.rows.clear()
    listed = bench.client.post(f"{BASE}/antigravity/add").json()
    assert listed["reason"] == "already_added" and captures == [1], "an account already listed is never captured again"


def test_a_refused_add_is_a_reason_and_never_the_exception(bench) -> None:
    _signed_in_own_terminal(bench)

    async def refuse(*_a: Any, **_k: Any) -> dict:
        raise HTTPException(409, {"code": "agy_write_failed", "detail": "errSecIO -36"})

    bench.patch.setattr(provider_agy_routes, "capture_login", refuse)
    answer = bench.client.post(f"{BASE}/antigravity/add")
    assert answer.status_code == 200 and answer.json()["reason"] == "add_failed" and "errSec" not in answer.text


def test_codex_own_login_is_added_as_a_pointer(bench) -> None:
    bench.present.add("codex")
    (bench.home / ".codex").mkdir()
    (bench.home / ".codex" / "auth.json").write_text("{}")
    bench.patch.setattr(default_login, "codex_login_id", lambda home: "w/u" if home == "~/.codex" else None)
    body = bench.client.post(f"{BASE}/codex/add").json()
    assert (body["account_id"], body["next"]) == ("codex", "wait_check")
    stored = json.loads(bench.config.read_text())["provider_accounts"]["accounts"][0]
    assert stored["codex_home"] == "~/.codex" and stored.get("managed") in (False, None)


def test_the_body_takes_nothing_but_an_account_id(bench) -> None:
    assert bench.client.post(f"{BASE}/claude/sign-in", json={"token": "x"}).status_code == 422
    assert bench.client.get(f"{BASE}/gemini").status_code == 422


def test_a_terminal_back_at_its_prompt_has_ended_and_an_unread_one_has_not(bench) -> None:
    session = asyncio.run(bench.manager.create_session(session_id="ses_9", project_name="x"))
    ended = lambda group: terminal_state.has_ended(bench.manager, session.id, read_group=lambda _pid: group)  # noqa: E731
    assert ended((7, 7)) is True and ended((7, 8)) is False and ended(None) is False
    bench.manager._sidecars.set_pending_install(session.id, "claude")
    assert ended((7, 7)) is False, "a command not typed yet has not ended"


def test_agy_start_makes_the_home_the_bridge_and_the_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, config = tmp_path / "gemini" / "antigravity-cli", tmp_path / "config.json"
    config.write_text(json.dumps({"launch_profiles": {"revision": 1, "profiles": []}}))
    monkeypatch.setenv("CLOUDE_AGY_HOME", str(home))
    monkeypatch.setattr(settings, "auth_config_file", str(config))
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "agy-profile-seeded").write_text("1")
    agy_start.prepare(config, tmp_path / "state")
    assert "statusLine" in json.loads((home / "settings.json").read_text())
    assert [p["id"] for p in json.loads(config.read_text())["launch_profiles"]["profiles"]] == ["agy-default"]
