
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException

from src.api.auth import require_auth
from src.api.provider_ledger_routes import _config_path, _unreadable
from src.config import settings
from src.core.account_switch import agy_rotate
from src.core.agy import accounts as agy_accounts, auto_capture, identity as agy_identity
from src.core.provider_ledger import poller

logger = structlog.get_logger()

router = APIRouter(tags=["provider-ledger"])

_CAPTURE_SENTENCES = {
    "no_identity": "no signed in email is known yet: open an antigravity session in carnivore and sign in there, and the account is added by itself",
    "owner_statusline": "antigravity uses your own status line command, so carnivore cannot read the signed in email: remove it from agy settings to let carnivore add the account",
    "no_live_login": "agy holds no login on this computer: sign in inside agy, then capture",
    "login_changed": "antigravity is now showing a different login than the one being added, so nothing was saved",
}


_COPY_SENTENCES = {
    "live_unreadable": "the keychain did not let carnivore read the antigravity login: unlock it or allow the read, then try again",
    "copy_unreadable": "the keychain did not let carnivore compare this login with the saved ones, so nothing was saved: unlock it or allow the read, then try again",
}

_NO_PROFILE_SENTENCE = "no signed in email is known yet and there is no antigravity launch profile: add an antigravity launch profile in settings, then add the account"


@router.post("/provider-ledger/agy/capture", dependencies=[Depends(require_auth)])
async def capture_agy_login() -> dict:
    """Capture the login agy holds right now as an antigravity account.

    Description: the account is named from the email in the newest agy status line state and gets its own id
      (``agy-<email slug>``); capturing the same login again refreshes that account's copy. The pointer moves to it.
    Output: ``{"account_id", "name", "created"}``.
    Raises: HTTPException(409) ``agy_no_identity`` (no agy has drawn its status line yet, so no email is known; the detail names the agy ``profile_id`` and the add finishes by itself
      on the ledger pass after agy reports an email) or ``agy_owner_statusline``
      (the owner's own status line command keeps the bridge from running) or
      ``agy_no_live_login`` (agy holds no login) or ``agy_live_unreadable`` (the keychain did not let it be read) or ``agy_write_failed`` (the keychain refused); HTTPException(500) config.json unreadable.
    Example: POST /api/v1/provider-ledger/agy/capture -> {"account_id": "agy-alice-example-com", "name": "alice@example.com", "created": true}
    """
    return await capture_login()


async def capture_login(
    expected_id: Optional[str] = None, *, report: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
    proof: Optional[Callable[[str], bool]] = None,
) -> dict:
    named = {} if expected_id is None else {"expected_id": expected_id, "report": report, "proof": proof}
    try:
        account, created = await asyncio.to_thread(agy_rotate.capture_account, _config_path(), **named)
    except agy_rotate.CaptureError as exc:
        detail = {"code": "agy_" + exc.code, "detail": _CAPTURE_SENTENCES[exc.code]}
        if exc.code == "no_identity" and expected_id is None:
            settings.drop_auth_config_cache()
            profile_id = agy_identity.agy_profile_id()
            if profile_id:
                detail["profile_id"] = profile_id
                auto_capture.arm()
            else:
                detail["detail"] = _NO_PROFILE_SENTENCE
        raise HTTPException(status_code=409, detail=detail) from exc
    except agy_accounts.AgyAccountError as exc:
        raise HTTPException(status_code=409, detail={"code": "agy_" + exc.code, "detail": _COPY_SENTENCES.get(exc.code, "the login could not be copied")}) from exc
    except (FileNotFoundError, ValueError) as exc:
        raise _unreadable(exc) from exc
    auto_capture.disarm()
    settings.drop_auth_config_cache()
    from src.api import session_account_listing

    session_account_listing.reset()
    poller.poll_soon(account.id)
    logger.info("agy_login_captured", account_id=account.id, created=created)
    return {"account_id": account.id, "name": account.name, "created": created}
