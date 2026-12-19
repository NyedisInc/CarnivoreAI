
from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from src.config.provider_accounts import ProviderAccount
from src.core.account_switch import copy_prompt, copy_prompt_launch, launch_env, session_pin
from src.core.account_switch.copy_prompt_launch import PreviousLogin, UNKNOWN_LOGIN
from src.core.account_switch.pane_account import PaneProfile

VAR = "CLAUDE_CONFIG_DIR"


def account(account_id: str, directory: str) -> ProviderAccount:
    return ProviderAccount(id=account_id, name=account_id, provider="claude", claude_config_dir=directory)


ACCOUNTS = [account("home", "/profiles/home"), account("work", "/profiles/work")]


@pytest.fixture(autouse=True)
def _world(monkeypatch: pytest.MonkeyPatch) -> Any:
    copy_prompt.clear()
    monkeypatch.setattr(session_pin, "all_accounts", lambda _path: list(ACCOUNTS))
    monkeypatch.setattr(launch_env, "_config_path", lambda: Path("/nonexistent/config.json"))
    yield
    copy_prompt.clear()


def fake_profile(value: Optional[str], readable: bool = True) -> Any:
    async def read(_socket: str, _name: str, _variable: str) -> PaneProfile:
        return PaneProfile(readable=readable, value=value)

    return read


def respawn(new_dir: Optional[str], *, old: Optional[str], readable: bool = True, chosen: Optional[str] = None) -> Dict[str, Optional[str]]:
    def account_env(*_args: Any, **_kwargs: Any) -> Dict[str, Optional[str]]:
        return {VAR: new_dir} if new_dir else {}

    original = launch_env.account_env
    launch_env.account_env = account_env  # type: ignore[assignment]
    try:
        return asyncio.run(launch_env.respawn_pane_env({}, claude_account=chosen, family="claude", pane=("cloude", "t"), read_profile=fake_profile(old, readable)))
    finally:
        launch_env.account_env = original  # type: ignore[assignment]


def noted() -> Optional[str]:
    note = copy_prompt.claim("t", 1)
    return note.account_id if note and note.moved else None


def unmoved() -> Optional[str]:
    note = copy_prompt.claim("t", 1)
    return note.account_id if note and not note.moved else None


def test_a_restart_in_place_that_changes_the_login_writes_the_note() -> None:
    respawn("/profiles/work", old="/profiles/home", chosen="work")
    assert noted() == "work"
    copy_prompt.clear()
    respawn("/profiles/work", old="/profiles/home")
    assert noted() == "work"


def test_a_restart_that_stays_on_the_same_login_writes_an_unmoved_note_replacing_an_older_one() -> None:
    copy_prompt.note_launch("t", "work")
    respawn("/profiles/home", old="/profiles/home", chosen="home")
    assert noted() is None and unmoved() == "home"


def test_the_default_login_is_a_login_like_any_other() -> None:
    respawn("/profiles/work", old=None)
    assert noted() == "work"
    copy_prompt.clear()
    respawn(None, old="/profiles/work")
    assert noted() is None


def test_an_unreadable_earlier_login_counts_only_when_the_launch_named_an_account() -> None:
    respawn("/profiles/work", old=None, readable=False)
    assert noted() is None and unmoved() == "work"
    respawn("/profiles/work", old=None, readable=False, chosen="work")
    assert noted() == "work"


def test_a_login_no_account_names_writes_nothing() -> None:
    respawn("/profiles/stranger", old="/profiles/home", chosen="work")
    assert noted() is None


def create(new_dir: str, *, resuming: Optional[PreviousLogin], chosen: Optional[str] = None) -> None:
    original = launch_env.account_env
    launch_env.account_env = lambda *_a, **_k: {VAR: new_dir}  # type: ignore[assignment]
    try:
        async def go() -> None:
            if resuming is None:
                await launch_env.new_pane_env({}, claude_account=chosen, family="claude", tmux_name="t")
            else:
                with copy_prompt_launch.resuming_from(resuming):
                    await launch_env.new_pane_env({}, claude_account=chosen, family="claude", tmux_name="t")

        asyncio.run(go())
    finally:
        launch_env.account_env = original  # type: ignore[assignment]


def test_a_wake_recreate_or_stopped_restart_that_moves_the_login_writes_the_note() -> None:
    create("/profiles/work", resuming=PreviousLogin(True, "/profiles/home"))
    assert noted() == "work"


def test_a_fresh_create_writes_no_note_and_a_resume_on_the_same_login_writes_an_unmoved_one() -> None:
    create("/profiles/work", resuming=None, chosen="work")
    assert noted() is None and unmoved() is None
    copy_prompt.clear()
    create("/profiles/work", resuming=PreviousLogin(True, "/profiles/work"))
    assert noted() is None and unmoved() == "work"
    create("/profiles/work", resuming=UNKNOWN_LOGIN)
    assert noted() is None and unmoved() == "work"
    create("/profiles/work", resuming=UNKNOWN_LOGIN, chosen="work")
    assert noted() == "work"


def test_the_recorded_launch_names_the_earlier_login() -> None:
    record = json.dumps({"account": {"mode": "x", "id": "home"}})
    assert copy_prompt_launch.previous_from_record(record, ACCOUNTS) == PreviousLogin(True, "/profiles/home")
    assert copy_prompt_launch.previous_from_record(json.dumps({"account": {"id": None}}), ACCOUNTS) == PreviousLogin(True, None)
    for bad in (None, "", "not json", json.dumps({"account": {"id": "gone"}}), json.dumps({"harness": "claude"})):
        assert copy_prompt_launch.previous_from_record(bad, ACCOUNTS) == UNKNOWN_LOGIN


def test_the_three_launch_call_sites_hand_over_what_the_note_needs() -> None:
    from src.api import recreate_action
    from src.core import session_manager
    from src.core.session_ops import restart

    assert "tmux_name=tmux_session_name" in inspect.getsource(session_manager.SessionManager.create_session)
    assert "resuming_from" in inspect.getsource(restart._create_replacement)
    assert "resuming_from" in inspect.getsource(recreate_action)
