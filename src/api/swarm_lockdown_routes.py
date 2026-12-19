
from __future__ import annotations

import sqlite3
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict

from src.api.auth import require_auth, security
from src.api.error_response import api_error
from src.core.api_keys.store import is_api_key
from src.core.swarm import lead_audit, lead_flag

router = APIRouter(prefix="/swarm/lockdown", tags=["swarm"], dependencies=[Depends(require_auth)])

Mode = Literal["off", "audit", "enforce"]


class LockdownModes(BaseModel):
    """The ranks to change; a rank left out keeps its stored mode. Example: {"project": "enforce"}"""

    model_config = ConfigDict(extra="forbid")

    alpha: Optional[Mode] = None
    company: Optional[Mode] = None
    project: Optional[Mode] = None
    seat: Optional[Mode] = None


async def owner_only(request: Request, credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> None:
    if (credentials is not None and is_api_key(credentials.credentials)) or request.scope.get("via_peer_link"):
        raise api_error(403, "lockdown_owner_only")


@router.get("")
async def get_lockdown() -> Dict[str, Any]:
    """The mode each rank runs under. Output: {"modes": {...}}. Example: GET /api/v1/swarm/lockdown -> {"modes": {"project": "audit", ...}}"""
    return await run_in_threadpool(lead_flag.status)


@router.put("", dependencies=[Depends(owner_only)])
async def put_lockdown(body: LockdownModes) -> Dict[str, Any]:
    """Set one or more ranks' modes. Output: {"modes": {...}} after the write. Raises: HTTPException 500 ``config_unwritable``.

    Example: PUT /api/v1/swarm/lockdown {"company": "enforce", "alpha": "enforce"} -> {"modes": {...}}
    """
    try:
        return await lead_flag.set_modes(body.model_dump(exclude_none=True))
    except (FileNotFoundError, ValueError, OSError) as exc:
        raise api_error(500, "config_unwritable", exc) from exc


@router.get("/log")
async def get_lockdown_log(limit: int = Query(100, ge=1, le=1000), agent_id: Optional[int] = None,
                           rule: Optional[str] = Query(None, max_length=64), since: Optional[float] = None) -> Dict[str, Any]:
    """The audit log, newest first. Inputs: limit; agent_id; rule; since (epoch seconds). Output: {"rows": [...]}.

    Raises: HTTPException 503 ``lockdown_log_unreadable``. Example: GET /api/v1/swarm/lockdown/log?agent_id=4&limit=20
    """
    try:
        rows = await run_in_threadpool(lead_audit.recent, limit, agent_id=agent_id, rule=rule, since=since)
    except (sqlite3.Error, OSError) as exc:
        raise api_error(503, "lockdown_log_unreadable", exc) from exc
    return {"rows": rows}
