
from __future__ import annotations

from typing import Any, Dict, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictStr, Field

from src.api.auth import require_auth
from src.plugins.host import forget_install, registry_boot
from src.plugins.host.peer_refusal import refuse_peer_token_writes

router = APIRouter(prefix="/cplug-owner", tags=["cplugs"], dependencies=[Depends(refuse_peer_token_writes), Depends(require_auth)])


class ResolveBody(BaseModel):
    """The owner's choice for a registry file older than its database."""

    model_config = ConfigDict(extra="forbid")
    choice: Literal["keep", "backup"]


@router.put("/registry/resolve")
async def put_resolve(body: ResolveBody, request: Request) -> Dict[str, Any]:
    """Keep the older file or use the backup, allow plugin writes again, then start and stop features as the chosen copy says.

    Output: ``{ok: true}``; 409 ``no_readable_copy`` when ``backup`` found nothing.
    """
    import asyncio  # noqa: PLC0415

    from src.core.boot.plugins import settle_feature_defaults  # noqa: PLC0415
    from src.plugins.host import runtime  # noqa: PLC0415

    host = runtime.host_for(request.app)
    if not await asyncio.to_thread(registry_boot.resolve, host.state_dir, body.choice):
        raise HTTPException(status_code=409, detail={"code": "no_readable_copy", "detail": "no readable copy was found; plugin settings stay read only"})
    await asyncio.to_thread(settle_feature_defaults, host.state_dir, False)
    await host.follow_switches()
    host.publish(runtime.CPLUGS_TOPIC)
    return {"ok": True}


class ForgetBody(BaseModel):
    """Which leftover install to forget."""

    model_config = ConfigDict(extra="forbid")
    name: StrictStr = Field(min_length=1, max_length=64)


@router.post("/forget")
async def post_forget(body: ForgetBody, request: Request) -> Dict[str, Any]:
    """Forget an install whose code and source folders are both measured gone. Output: ``{forgot, data_folder_removed}``.

    Refused (nothing changed): 404 ``forget_unknown``, 409 ``plugin_loaded``, 409 ``folder_present``, 409 ``folder_unreadable``, 503 ``forget_failed``.
    Its data is deleted only when the folder is empty.
    """
    import asyncio  # noqa: PLC0415

    from src.plugins.host import runtime  # noqa: PLC0415

    host = runtime.host_for(request.app)
    try:
        answer = await asyncio.to_thread(forget_install.forget, host.state_dir, body.name)
    except forget_install.ForgetRefused as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "detail": exc.detail}) from exc
    host.publish(runtime.CPLUGS_TOPIC)
    return answer
