
from __future__ import annotations

import re
from typing import Any, Dict, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from src.api.auth import require_auth
from src.core import ui_preferences_store
from src.core.preferences_push.broadcast import broadcast_changed
from src.core.terminal_viewers import whoami
from src.core.ui_preferences.constants import DEVICE_ID_PATTERN

logger = structlog.get_logger()

router = APIRouter(tags=["whoami"], dependencies=[Depends(require_auth)])
_DEVICE_ID = re.compile(DEVICE_ID_PATTERN)


class DeviceNameRequest(BaseModel):
    """The body of a device rename: the name to show, or None to clear it."""

    name: Optional[str] = None
    client_id: Optional[str] = None


def _store(request: Request) -> Any:
    store = getattr(request.app.state, "ui_preferences_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="preferences are not available")
    return store


@router.get("/sessions/{session_id}/whoami")
async def session_whoami(session_id: str, request: Request) -> Dict[str, Any]:
    """The owner, this computer and who is watching one live session. Errors: 404 unknown session."""
    if session_id not in request.app.state.services.registry.sessions:
        raise HTTPException(status_code=404, detail="unknown session")
    return whoami.answer_for(_store(request).read, session_id)


@router.put("/devices/{device_id}/name")
async def set_device_name(device_id: str, body: DeviceNameRequest, request: Request) -> Dict[str, Any]:
    """Name (or, with a null name, un-name) one device. Output: ``{device_id, name}``. Errors: 422 bad id or name; 409 preferences_stale."""
    if not _DEVICE_ID.match(device_id):
        raise HTTPException(status_code=422, detail="device_id must be 8 to 64 letters, digits, - or _")
    store = _store(request)
    names = whoami.stored_device_names(store.read)
    if body.name is None or not body.name.strip():
        names.pop(device_id, None)
    else:
        names[device_id] = body.name
    result = store.update({"device_names": names})
    if result.status == ui_preferences_store.REJECTED_INVALID:
        raise HTTPException(status_code=422, detail=result.detail or "refused")
    if result.status == ui_preferences_store.STALE_REVISION:
        raise HTTPException(status_code=409, detail="preferences_stale")
    if result.status == ui_preferences_store.COMMITTED:
        await broadcast_changed(request.app.state, result, body.client_id)
    logger.info("device_name_set", cleared=device_id not in names)
    return {"device_id": device_id, "name": names.get(device_id)}
