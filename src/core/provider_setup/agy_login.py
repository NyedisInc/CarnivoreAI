
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Collection, Dict, Optional, Tuple

from src.core.agy import accounts as agy_accounts, install as agy_install, ledger as agy_ledger, login_swap
from src.core.agy.state import read_state
from src.core.attention.agy_conversation import agy_pid_under, message_sent
from src.core.attention.parent_map import descendants
from src.core.provider_setup import terminal_state
from src.core.provider_setup.attempts import Attempt, ProviderAttempts
from src.core.provider_setup.terminal_state import TableReader
from src.core.session_delivery.typed_watch import TYPED

FRESH_SECONDS = 5 * 60.0


@dataclass(frozen=True)
class AgyLogin:

    email: str
    account_id: str
    written_at: float


def _login_of(state: Optional[Dict[str, Any]]) -> Optional[AgyLogin]:
    email = (state or {}).get("email")
    if not isinstance(email, str) or not email.strip():
        return None
    written = (state or {}).get("written_at")
    try:
        account_id = agy_accounts.account_id_for_email(email.strip())
    except agy_accounts.AgyAccountError:
        return None
    return AgyLogin(email.strip(), account_id, float(written) if isinstance(written, (int, float)) and not isinstance(written, bool) else 0.0)


def last_seen(state_dir: Path) -> Optional[AgyLogin]:
    return _login_of(agy_ledger.newest_state(state_dir))


def _agy_in(manager: Any, attempt: Attempt, read_table: Optional[TableReader]) -> Tuple[bool, Optional[int]]:
    pid = getattr(manager._registry.backends.get(attempt.session_id), "pid", None)
    rows = (read_table or terminal_state.list_process_table)() if isinstance(pid, int) else None
    if not rows:
        return False, None
    return True, agy_pid_under(pid, {r.pid: r.ppid for r in rows}, {r.pid: r.command for r in rows})


def alone(manager: Any, attempt: Attempt) -> bool:
    own = _agy_in(manager, attempt, None)[1]
    rows = terminal_state.list_process_table() if own is not None else None
    if not rows:
        return False
    ours = {own, *descendants(own, {row.pid: row.ppid for row in rows})}
    return set(login_swap.running_pids({row.pid: row.command for row in rows})) <= ours


def see_arrived(manager: Any, attempt: Attempt, attempts: ProviderAttempts, account_id: str, live: Optional[str]) -> None:
    attempts.see(account_id, live, alone=alone(manager, attempt))


def is_arrived(manager: Any, attempt: Attempt, attempts: ProviderAttempts, account_id: str, live: str) -> bool:
    see_arrived(manager, attempt, attempts, account_id, live)
    return attempts.still_seen(account_id, live)


def state_in(manager: Any, attempt: Attempt, state_dir: Path, *, read_table: Optional[TableReader] = None) -> Optional[Dict[str, Any]]:
    state = read_state(state_dir, _agy_in(manager, attempt, read_table)[1])
    login = _login_of(state)
    return state if login is not None and login.written_at >= attempt.started_at else None


def shown_in(manager: Any, attempt: Attempt, state_dir: Path, *, read_table: Optional[TableReader] = None) -> Optional[AgyLogin]:
    login = _login_of(state_in(manager, attempt, state_dir, read_table=read_table))
    if login is None:
        return None
    attempt.shown = True
    if attempt.held_login and attempt.found_id is None:
        attempt.found_id = login.account_id
    return login


def only_signing_in(manager: Any, attempt: Attempt, state_dir: Path) -> bool:
    if attempt.held_login or attempt.shown or agy_install.owner_statusline():
        return False
    readable, pid = _agy_in(manager, attempt, None)
    return readable and not (read_state(state_dir, pid) or {}).get("email")


def nobody_typed(manager: Any, attempt: Attempt) -> bool:
    pid = _agy_in(manager, attempt, None)[1]
    name = getattr(manager._registry.sessions.get(attempt.session_id), "tmux_session", None)
    return pid is not None and name is not None and TYPED.typed(name) is False and message_sent(pid) is False


class LoginNotSure(Exception):
    pass


def save_held(attempts: ProviderAttempts, account_id: str, state_dir: Path) -> bool:
    with agy_accounts.swap_lock(state_dir):
        held = attempts.held
        still_live = held is not None and agy_accounts.read_live() == held
        if attempts.held_for is None and held is not None and (still_live or agy_accounts.read_copy(account_id) == held):
            attempts.held_for = account_id
        if held is None or attempts.held_for != account_id:
            raise LoginNotSure(account_id)
        agy_accounts.save_copy(account_id, held)
        if still_live:
            login_swap.mark_proven(state_dir)
        return still_live


def arrived(attempt: Attempt, login: Optional[AgyLogin], listed: Collection[str]) -> bool:
    return login is not None and login.account_id not in listed and login.account_id != attempt.found_id
