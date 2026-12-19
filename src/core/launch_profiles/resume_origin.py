
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterator, MutableMapping, Optional

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


@dataclass
class Mark:

    alive: bool = True
    owner: bool = False


_MARK: ContextVar[Optional[Mark]] = ContextVar("resume_origin_mark", default=None)


def owner_click() -> bool:
    mark = _MARK.get()
    return mark is not None and mark.alive and mark.owner


def note_owner_signin() -> None:
    mark = _MARK.get()
    if mark is not None:
        mark.owner = True


@contextmanager
def as_owner() -> Iterator[None]:
    token = _MARK.set(Mark(owner=True))
    try:
        yield
    finally:
        _MARK.reset(token)


class OwnerOriginMiddleware:

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or str(scope.get("path", "")).rstrip("/").endswith("/mcp"):
            await self.app(scope, receive, send)
            return
        mark = Mark()
        token = _MARK.set(mark)
        try:
            await self.app(scope, receive, send)
        finally:
            mark.alive = False
            _MARK.reset(token)
