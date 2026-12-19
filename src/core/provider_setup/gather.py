
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional

import structlog

from src.config.provider_accounts import DEFAULT_CLAUDE_CONFIG_DIR, DEFAULT_CODEX_HOME, ProviderAccount
from src.core.provider_ledger import accounts_store, default_login, poller
from src.core.provider_ledger.credentials import claude_identity_path, is_default_claude_dir
from src.core.provider_ledger.login_guard import live_login_session
from src.core.provider_setup import agy_login, login_files, terminal_state
from src.core.provider_setup.attempts import Attempt, ProviderAttempts, new_attempt
from src.core.provider_setup.decide import Facts, HelperTerminal, LiveLogin, Login, sign_in_is_over
from src.core.provider_setup.installers import installed_state

logger = structlog.get_logger(__name__)

_LOGIN_OF = {"ok": "yes", "rate_limited": "yes", "missing": "no", "refused": "no", "expired": "expired", "error": "failed"}


@dataclass(frozen=True)
class Reading:

    facts: Facts
    account_id: Optional[str] = None
    account_name: Optional[str] = None
    other_name: Optional[str] = None
    session_id: Optional[str] = None
    login: Optional[agy_login.AgyLogin] = None
    can_replace: bool = False


def _terminal(manager: Any, attempt: Optional[Attempt], now: float, *, runs_agy: bool = False) -> Optional[HelperTerminal]:
    if attempt is None:
        return None
    ended_for = attempt.note(terminal_state.has_ended(manager, attempt.session_id, runs_agy=runs_agy), now)
    return HelperTerminal(age=now - attempt.started_at, ended_for=ended_for)


def _live_id(manager: Any, attempt: Optional[Attempt]) -> Optional[str]:
    return attempt.session_id if attempt is not None and terminal_state.is_live(manager, attempt.session_id) else None


def gather(provider: str, *, account_id: Optional[str], manager: Any, attempts: ProviderAttempts, config_path: Path, state_dir: Path) -> Reading:
    now = time.time()
    installed = installed_state(provider)
    if installed != "yes":
        if attempts.install is None:
            running = manager._sidecars.install_session_for(provider)
            if running and terminal_state.is_live(manager, running):
                attempts.install = new_attempt(manager, running)
        facts = Facts(provider, installed=installed, install=_terminal(manager, attempts.install, now))
        return Reading(facts, session_id=_live_id(manager, attempts.install))
    try:
        accounts = accounts_store.list_accounts(config_path)
    except (FileNotFoundError, OSError, ValueError) as exc:
        logger.warning("provider_setup_accounts_unreadable", provider=provider, error=type(exc).__name__)
        return Reading(Facts(provider, accounts_readable=False))
    mine = [a for a in accounts if a.provider == provider]
    if provider == "antigravity":
        return _antigravity(mine, manager, attempts, state_dir, now)
    return _managed(provider, mine, account_id, manager, attempts, now)


def _managed(provider: str, mine: List[ProviderAccount], account_id: Optional[str], manager: Any, attempts: ProviderAttempts, now: float) -> Reading:
    wanted = account_id or (attempts.sign_in.account_id if attempts.sign_in else None)
    account = next((a for a in mine if a.id == wanted), None)
    if account is None:
        return Reading(Facts(provider, unlisted_login=_unlisted_codex_login(provider, mine), add_refusal=attempts.add_refusal))
    attempt = attempts.sign_in if attempts.sign_in and attempts.sign_in.account_id == account.id else None
    if attempt is None:
        live = live_login_session(manager, account.id)
        if live is not None:
            attempt = attempts.sign_in = new_attempt(manager, live[0], account_id=account.id)
    row = next((r for r in poller.snapshot().accounts if r.id == account.id), None)
    login: Login = _LOGIN_OF.get(row.credential_state, "unmeasured") if row else "unmeasured"  # type: ignore[assignment]
    if login == "unmeasured" and login_files.login_file(account) == "absent":
        login = "no"
    shared = login_files.shares_folder_with(account, mine)
    other = (shared or _same_login(provider, account, mine)) if login == "yes" else None
    expected = attempt.expected_identity if attempt else None
    facts = Facts(
        provider, has_account=True, login=login, same_folder_as=shared, same_login_as=other, sign_in=_terminal(manager, attempt, now),
        different_identity=bool(expected and row and row.identity and row.identity != expected),
        landed=login != "yes" and attempt is not None and login_files.landed_since(account, attempt),
        replacing=attempt is not None and attempt.replaces is not None and ((row.identity if row else None) or "") == attempt.replaces,
    )
    return Reading(
        facts, account.id, account.name, other, _live_id(manager, attempt),
        can_replace=shared is None and not login_files.is_tools_own_folder(account),
    )


def _unlisted_codex_login(provider: str, mine: List[ProviderAccount]) -> bool:
    if provider != "codex" or default_login.codex_login_id(DEFAULT_CODEX_HOME) is None:
        return False
    return not (
        default_login.accounts_pointing_at_default(mine, provider="codex") or default_login.codex_accounts_matching_default_identity(mine)
    )


def _same_login(provider: str, account: ProviderAccount, mine: List[ProviderAccount]) -> Optional[str]:
    if provider == "codex":
        login = default_login.codex_login_id(account.codex_home)
        same = (a for a in mine if a.id != account.id and login and default_login.codex_login_id(a.codex_home) == login)
        return next((a.name for a in same), None)
    identity = default_login.login_identity(claude_identity_path(account.claude_config_dir))
    if identity is None:
        return None
    for other in mine:
        if other.id != account.id and default_login.login_identity(claude_identity_path(other.claude_config_dir)) == identity:
            return other.name
    if not is_default_claude_dir(account.claude_config_dir):
        if default_login.login_identity(claude_identity_path(DEFAULT_CLAUDE_CONFIG_DIR)) == identity:
            from src.core.provider_ledger.poller_scan import DEFAULT_LOGIN_NAME

            return DEFAULT_LOGIN_NAME
    return None


def _live_login(manager: Any, attempts: ProviderAttempts, arrived_id: Optional[str]) -> LiveLogin:
    from src.core.agy import accounts as agy_accounts

    try:
        live = agy_accounts.read_live()
    except agy_accounts.AgyAccountError:
        attempts.live_refused = True
        return "unreadable"
    attempts.live_refused = False
    if arrived_id is not None and attempts.sign_in is not None:
        agy_login.see_arrived(manager, attempts.sign_in, attempts, arrived_id, live)
    return "none" if live is None else "found"


def _antigravity(mine: List[ProviderAccount], manager: Any, attempts: ProviderAttempts, state_dir: Path, now: float) -> Reading:
    from src.core.agy import install as agy_install

    attempt = attempts.sign_in
    live_id = _live_id(manager, attempt)
    new = next((a for a in mine if a.id == attempts.added_id), None)
    if new is None and attempt is not None:
        new = next((a for a in mine if a.id not in attempt.known_ids), None)
    if new is not None:
        return Reading(Facts("antigravity", newly_added=True), new.id, new.name, None, live_id)
    terminal = _terminal(manager, attempt, now, runs_agy=True)
    waiting = attempt is not None and terminal is not None and not sign_in_is_over(terminal)
    own = agy_login.shown_in(manager, attempt, state_dir) if attempt else None
    login = own if own or waiting else agy_login.last_seen(state_dir)
    ids = {a.id for a in mine}
    listed = next((a for a in mine if login and a.id == login.account_id), None)
    arrived = waiting and attempt is not None and agy_login.arrived(attempt, login, ids)
    moved = attempt is not None and login is not None and attempt.moved_id == login.account_id
    facts = Facts(
        "antigravity", sign_in=terminal, agy_login="none" if login is None else "listed" if listed else "unlisted",
        login_is_fresh=login is not None and now - login.written_at <= agy_login.FRESH_SECONDS,
        arrived=arrived,
        login_saved=bool(attempt and listed and attempt.saved_id == listed.id), save_failed=bool(attempt and listed and attempt.unsaved_id == listed.id),
        save_unsure=bool(attempt and listed and attempt.unsure_id == listed.id),
        missed_twice=attempt is not None and attempt.misses >= 2, own_terminal=own is not None,
        add_refusal=None if attempts.add_refusal == "moved" and arrived and not moved else attempts.add_refusal,
        owner_statusline=own is None and agy_install.owner_statusline(),
        processes_unreadable=own is None and not terminal_state.list_process_table(),
        live_login=_live_login(manager, attempts, login.account_id if arrived and login else None) if attempts.live_refused or (own is not None and listed is None) else "found",
        moved_twice=moved and attempt is not None and attempt.moves >= 2,
        unheld=attempts.held is None,
    )
    return Reading(facts, other_name=listed.name if listed else None, session_id=live_id, login=login)
