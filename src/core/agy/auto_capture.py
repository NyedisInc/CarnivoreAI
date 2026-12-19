
from __future__ import annotations

import asyncio
import time
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import structlog

logger = structlog.get_logger()

ARM_SECONDS = 30 * 60

_armed_until: float = 0.0
_armed_at: float = 0.0
_find: Optional[Callable[[], Optional[str]]] = None
_report: Optional[Callable[[], Optional[Dict[str, Any]]]] = None
_proof: Optional[Callable[[str, str], bool]] = None
_done: Optional[Callable[[], None]] = None


def arm(
    now: Optional[float] = None, *, find: Optional[Callable[[], Optional[str]]] = None,
    report: Optional[Callable[[], Optional[Dict[str, Any]]]] = None, proof: Optional[Callable[[str, str], bool]] = None, done: Optional[Callable[[], None]] = None,
) -> None:
    global _armed_until, _armed_at, _find, _report, _proof, _done
    _find, _report, _proof, _done = find, report, proof, done
    _armed_at = time.time() if now is None else now
    _armed_until = _armed_at + ARM_SECONDS


def armed(now: Optional[float] = None) -> bool:
    return (time.time() if now is None else now) < _armed_until


def disarm() -> None:
    global _armed_until, _find, _report, _proof, _done
    _armed_until, _find, _report, _proof, _done = 0.0, None, None, None, None


def _fresh_new_email(config_path: Path, state_dir: Path) -> Optional[str]:
    from src.core.agy import accounts as agy_accounts, ledger as agy_ledger
    from src.core.provider_ledger import accounts_store

    if _find is not None:
        return _find()
    state = agy_ledger.newest_state(state_dir)
    written = (state or {}).get("written_at")
    if state is None or not isinstance(written, (int, float)) or isinstance(written, bool) or written < _armed_at:
        return None
    wanted = agy_accounts.account_id_for_email(str(state["email"]).strip())
    return None if any(a.id == wanted for a in accounts_store.list_accounts(config_path)) else wanted


def capture_if_armed(config_path: Path, state_dir: Optional[Path] = None) -> Optional[str]:
    if not armed():
        return None
    from src.core.account_switch import agy_rotate
    from src.core.agy import accounts as agy_accounts
    from src.core.agy.install import ensure_installed

    sd = state_dir or agy_rotate._state_dir()
    ensure_installed(sd)
    try:
        wanted = _fresh_new_email(config_path, sd)
        if wanted is None:
            return None
        proof = None if _proof is None else partial(_proof, wanted)
        account, created = agy_rotate.capture_account(config_path, state_dir=sd, expected_id=wanted, report=_report, proof=proof)
    except agy_rotate.CaptureError as exc:
        if exc.code not in ("no_identity", "owner_statusline", "login_changed", "no_live_login"):
            disarm()
        return None
    except (agy_accounts.AgyAccountError, FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("agy_auto_capture_failed", error=type(exc).__name__)
        if getattr(exc, "code", None) != "login_moved":
            disarm()
        return None
    if created:
        if _done is not None:
            _done()
        disarm()
    logger.info("agy_auto_captured", account_id=account.id, created=created)
    return account.id if created else None


async def after_pass() -> Optional[str]:
    if not armed():
        return None
    from src.config import settings
    from src.core.provider_ledger import poller
    from src.core.provider_ledger.poller_state import default_config_path

    account_id = await asyncio.to_thread(capture_if_armed, default_config_path())
    if account_id:
        from src.api import session_account_listing

        settings.drop_auth_config_cache()
        session_account_listing.reset()
        poller.poll_soon(account_id)
    return account_id
