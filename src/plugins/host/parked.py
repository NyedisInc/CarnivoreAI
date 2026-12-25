
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from src.api.auth import require_auth
from src.plugins.host.runtime import require_enabled

_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


class RouteSlot:

    def __init__(self) -> None:
        self.router = APIRouter()

    def show(self, *routers: APIRouter) -> None:
        del self.router.routes[:]
        for shown in routers:
            self.router.include_router(shown)


def not_loaded(cplug_id: str) -> HTTPException:
    return HTTPException(status_code=503, detail={"code": "cplug_unavailable", "detail": f"the {cplug_id} plugin is starting"})


def gate(cplug_id: str, prefix: str) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[f"cplug:{cplug_id}"], dependencies=[Depends(require_auth), Depends(require_enabled(cplug_id))])

    @router.api_route("/{rest:path}", methods=_METHODS, include_in_schema=False)
    async def refuse(rest: str) -> None:
        """Reached only while the feature is on and its code is still loading. Inputs: rest (the path). Raises: 503."""
        raise not_loaded(cplug_id)

    return router
