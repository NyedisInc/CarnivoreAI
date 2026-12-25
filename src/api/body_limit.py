
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from typing import Any, Awaitable, Callable, MutableMapping, Optional

import jwt
import structlog
from starlette.datastructures import Headers
from starlette.requests import ClientDisconnect

from src.api.agent_auth import SESSION_HEADER
from src.config import settings
from src.config.uploads import UploadsConfig
from src.core.api_keys import store as api_key_store
from src.core.federation import peer_token
from src.core.mcp import token_store

logger = structlog.get_logger()

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

KiB = 1024
MiB = 1024 * KiB
ANON_BYTES = 64 * KiB
DEFAULT_BYTES = 8 * MiB


def _uploads() -> int:
    try:
        cfg = settings.load_auth_config().uploads
    except (OSError, ValueError):
        cfg = UploadsConfig()
    return (max(cfg.max_size_mb, cfg.max_file_size_mb) + 1) * MiB


def _mcp() -> int:
    from src.core.mcp import protocol  # noqa: PLC0415

    return protocol.max_read_bytes() + MiB


_LARGE: tuple[tuple[re.Pattern[str], Callable[[], Optional[int]]], ...] = tuple(
    (re.compile(pattern), limit) for pattern, limit in (
        (r"/api/v1/sessions/upload-(?:file|image)", _uploads),
        (r"/api/v1/swarm/agents/[^/]+/upload-file", _uploads),
        (r"/api/v1/cplugs/[^/]+/(?:items|lists)/.+/files", _uploads),
        (r"/api/v1/(?:companies|projects)/.+/image", _uploads),
        (r"/api/v1/sessions/.+/background/image", _uploads),
        (r"/api/v1/ai/transcribe", lambda: 26 * MiB),
        (r"/api/v1/cplugs/reviewboard/scratch", lambda: 24 * MiB),
        (r"/api/v1/cplugs/reviewboard/boards/[^/]+/attachments", lambda: 30 * MiB),
        (r"/api/v1/cplugs/reviewboard/boards(?:/live|/[^/]+/(?:revisions|live(?:/milestone)?))?", lambda: 40 * MiB),
        (r"/api/v1/cplugs/crate/folders/primary/crates/upload", lambda: None),
        (r"/mcp", _mcp),
        (r"/api/v1/federation/swarm/proxy", _mcp),
        (r"/api/v1/federation/pack/migrate/prepare", lambda: 40 * MiB),
    ))

_WEBHOOK = re.compile(r"/api/v1/cplugs/[^/]+/webhook/.+")


def large_limit(path: str) -> tuple[bool, Optional[int]]:
    for pattern, limit in _LARGE:
        if pattern.fullmatch(path):
            return True, limit()
    return False, None


def _bearer(scope: Scope) -> str:
    value = Headers(scope=scope).get("authorization", "")
    return value[7:].strip() if value[:7].lower() == "bearer " else ""


def _signed_in(token: str) -> bool:
    try:
        claims = jwt.decode(token, settings.load_auth_config().jwt_secret, algorithms=["HS256"], options={"verify_exp": False})
    except (jwt.InvalidTokenError, OSError, ValueError):
        return False
    return claims.get("typ") == "access"


async def known_bearer(scope: Scope) -> bool:
    token = _bearer(scope)
    if not token:
        return False
    if api_key_store.is_api_key(token):
        try:
            return await asyncio.to_thread(api_key_store.get_store().authenticate, token) is not None
        except (sqlite3.Error, OSError):
            return False
    if token_store.is_token(token):
        return await asyncio.to_thread(token_store.get_store().authenticate, token) is not None
    if _signed_in(token) or peer_token.signed_here(token):
        return True
    manager = getattr(getattr(scope.get("app"), "state", None), "session_manager", None)
    session_id = Headers(scope=scope).get(SESSION_HEADER, "").strip()
    return bool(manager and session_id) and manager.hook_tokens.verify(session_id, token)


async def limit_for(scope: Scope) -> Optional[int]:
    path = scope.get("path", "")
    if _WEBHOOK.fullmatch(path):
        return MiB
    if not (scope.get("mesh_peer") or scope.get("via_peer_link") or await known_bearer(scope)):
        return ANON_BYTES
    listed, limit = large_limit(path)
    return limit if listed else DEFAULT_BYTES


def _declared_length(scope: Scope) -> int:
    value = Headers(scope=scope).get("content-length", "")
    return int(value) if value.isdigit() else 0


async def _refuse(scope: Scope, send: Send, limit: int) -> None:
    status = 401 if limit == ANON_BYTES and _bearer(scope) else 413
    logger.warning("request_body_too_large", path=scope.get("path", ""), limit_bytes=limit, status=status)
    size = f"{limit // MiB} MB" if limit >= MiB else f"{limit // KiB} KB"
    detail = ("this sign-in is not known here. sign in again, then resend." if status == 401
              else f"this request is too large: this call takes at most {size} here. send less, or sign in first.")
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), (b"connection", b"close")]})
    await send({"type": "http.response.body", "body": body})


class BodyLimitMiddleware:

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit: Optional[int] = ANON_BYTES
        resolved = False

        async def fits(size: int) -> bool:
            nonlocal limit, resolved
            if size > ANON_BYTES and not resolved:
                limit, resolved = await limit_for(scope), True
            return limit is None or size <= limit

        if not await fits(_declared_length(scope)):
            await _refuse(scope, send, limit)
            return
        got, over, started = 0, False, False

        async def counted() -> Message:
            nonlocal got, over
            if over:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                got += len(message.get("body", b""))
                if not await fits(got):
                    over = True
                    return {"type": "http.disconnect"}
            return message

        async def held(message: Message) -> None:
            nonlocal started
            if over and not started:
                return
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, held)
        except ClientDisconnect:
            if not over:
                raise
        if over and not started:
            await _refuse(scope, send, limit)
