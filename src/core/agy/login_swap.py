
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

import structlog

from src.core.agy import accounts, state as agy_state
from src.core.agy.accounts import AgyAccountError
from src.core.attention.agy_conversation import is_agy
from src.core.claude_resume_argv import list_process_table

logger = structlog.get_logger()


class AgyRunning(AgyAccountError):

    def __init__(self, pids: List[int]) -> None:
        super().__init__("running")
        self.pids = pids


def running_pids(commands: Mapping[int, str]) -> List[int]:
    return sorted(pid for pid, command in commands.items() if is_agy(command))


def _refuse_while_running(state_dir: Path) -> None:
    rows = list_process_table()
    if not rows:
        raise AgyAccountError("processes_unreadable")
    pids = running_pids({row.pid: row.command for row in rows})
    if pids:
        raise AgyRunning(pids)
    agy_state.prune(state_dir, set())


def mark_proven(state_dir: Path) -> None:
    rows = list_process_table()
    if rows:
        agy_state.prune(state_dir, {row.pid for row in rows})
    try:
        agy_state.prove(state_dir)
    except OSError as exc:
        logger.warning("agy_login_proof_not_noted", error=type(exc).__name__)


def _only_current_was_open(state_dir: Path, current: str) -> bool:
    try:
        return agy_state.closed_since_proven(state_dir) == {current}
    except OSError:
        return False


def activate(account_id: str, *, account_ids: Callable[[], Iterable[str]], read_pointer: Callable[[], Optional[str]], state_dir: Path,
             move_pointer: Callable[[str], Any]) -> None:
    with accounts.swap_lock(state_dir):
        _refuse_while_running(state_dir)
        ids = set(account_ids())
        pointer = read_pointer()
        current = pointer if pointer in ids else None
        copies: Dict[str, Optional[str]] = {one: accounts.read_copy(one) for one in sorted(ids | {account_id})}
        target = copies[account_id]
        if target is None:
            raise AgyAccountError("no_copy")
        item = accounts.live_item(only_one=True)
        if item.blob is None:
            raise AgyAccountError("no_live_login")
        if item.blob not in copies.values():
            if current is None:
                raise AgyAccountError("live_not_saved")
            if not _only_current_was_open(state_dir, current):
                raise AgyAccountError("live_other_account")
            if current == account_id:
                return
            accounts.save_copy(current, item.blob)
        _refuse_while_running(state_dir)
        if item.blob != target:
            accounts.write_live(item, target)
        move_pointer(account_id)
        try:
            _refuse_while_running(state_dir)
        except AgyAccountError as exc:
            raise AgyAccountError("may_not_hold") from exc
        mark_proven(state_dir)
    logger.info("agy_account_activated", account_id=account_id, previous=current)
