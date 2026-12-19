
from __future__ import annotations

import contextvars
import json
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, List, Mapping, Optional

import structlog

from src.config.provider_accounts import ProviderAccount, profile_dir_for
from src.core.account_switch import copy_prompt
from src.core.provider_ledger.login_command import PROFILE_ENV_VARS

logger = structlog.get_logger()

CLAUDE_PROFILE_VAR: str = PROFILE_ENV_VARS["claude"]


@dataclass(frozen=True)
class PreviousLogin:

    known: bool
    config_dir: Optional[str] = None


UNKNOWN_LOGIN = PreviousLogin(known=False)
_previous: contextvars.ContextVar[Optional[PreviousLogin]] = contextvars.ContextVar("copy_prompt_previous_login", default=None)


def previous_from_record(raw_record: Optional[str], accounts: List[ProviderAccount]) -> PreviousLogin:
    try:
        record = json.loads(raw_record) if raw_record else None
    except (TypeError, ValueError):
        return UNKNOWN_LOGIN
    account = record.get("account") if isinstance(record, dict) else None
    if not isinstance(account, dict) or "id" not in account:
        return UNKNOWN_LOGIN
    if account["id"] is None:
        return PreviousLogin(True, None)
    found = next((a for a in accounts if a.id == account["id"] and a.provider == "claude"), None)
    return PreviousLogin(True, profile_dir_for(found)) if found is not None else UNKNOWN_LOGIN


@contextmanager
def resuming_from(previous: PreviousLogin) -> Iterator[None]:
    token = _previous.set(previous)
    try:
        yield
    finally:
        _previous.reset(token)


def _profile_account(accounts: List[ProviderAccount], config_dir: Optional[str]) -> Optional[str]:
    from src.core.account_switch.pane_account import PaneProfile, account_for_profile

    return account_for_profile(accounts, "claude", PaneProfile(readable=True, value=config_dir))


def _decide(accounts: List[ProviderAccount], tmux_name: str, merged: Mapping[str, Optional[str]], previous: PreviousLogin, explicit: bool) -> bool:
    new_dir = merged.get(CLAUDE_PROFILE_VAR)
    moved = (not copy_prompt.same_profile(previous.config_dir, new_dir)) if previous.known else explicit
    account_id = _profile_account(accounts, new_dir)
    if account_id is None:
        copy_prompt.forget(tmux_name)
        return False
    copy_prompt.note_launch(tmux_name, account_id, moved=moved)
    return True


async def note_respawn(socket: str, tmux_name: str, merged: Mapping[str, Optional[str]], *, explicit: bool,
                       read_profile: Optional[Any] = None) -> bool:
    import asyncio

    from src.core.account_switch import launch_env, pane_account, session_pin

    try:
        accounts = await asyncio.to_thread(session_pin.all_accounts, launch_env._config_path())
        profile = await (read_profile or pane_account.read_pane_profile)(socket, tmux_name, CLAUDE_PROFILE_VAR)
    except (FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("account_move_unreadable", tmux_name=tmux_name, error_type=type(exc).__name__)
        copy_prompt.forget(tmux_name)
        return False
    previous = PreviousLogin(True, profile.value) if profile.readable else UNKNOWN_LOGIN
    return _decide(accounts, tmux_name, merged, previous, explicit)


async def note_create(tmux_name: str, merged: Mapping[str, Optional[str]], *, explicit: bool) -> bool:
    import asyncio

    from src.core.account_switch import launch_env, session_pin

    previous = _previous.get()
    if previous is None:
        copy_prompt.forget(tmux_name)
        return False
    try:
        accounts = await asyncio.to_thread(session_pin.all_accounts, launch_env._config_path())
    except (FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("account_move_unreadable", tmux_name=tmux_name, error_type=type(exc).__name__)
        return False
    return _decide(accounts, tmux_name, merged, previous, explicit)


async def previous_login(raw_record: Optional[str]) -> PreviousLogin:
    return previous_from_record(raw_record, await accounts_snapshot())


async def accounts_snapshot() -> List[ProviderAccount]:
    import asyncio

    from src.core.account_switch import launch_env, session_pin

    try:
        return await asyncio.to_thread(session_pin.all_accounts, launch_env._config_path())
    except (FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("account_move_unreadable", error_type=type(exc).__name__)
        return []

