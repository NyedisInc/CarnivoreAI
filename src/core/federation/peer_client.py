
from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple

import structlog

from src.core.federation import peer_http, peer_prove, peer_token
from src.core.federation.pairing import PROTOCOL_MAJOR
from src.core.relay_identity.device_key import b64url as _b64url

logger = structlog.get_logger()

API = "/api/v1/federation"
REQUEST_TIMEOUT = 5.0
REFRESH_MARGIN = 180.0
MAX_CONCURRENT_CHANNELS = 4
DEFAULT_IDLE_TTL = 55.0
CHURN_WINDOW_SECONDS = 60.0
CHURN_WARN_THRESHOLD = 30


def _url(path: str) -> str:
    return path if path.startswith("/api/") else f"/api/v1{path}"


class PeerUnreachable(Exception):

    def __init__(self, message: str, hard: bool = False) -> None:
        super().__init__(message)
        self.hard = hard


class PeerRefused(Exception):

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Route:

    kind: str
    target: Any
    tag: str = ""


@dataclass
class _PooledConn:

    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    last_used: float


def _close_writer(writer: Any) -> None:
    with contextlib.suppress(Exception):
        writer.close()


def _is_stale_reuse_error(exc: BaseException) -> bool:
    if isinstance(exc, asyncio.IncompleteReadError):
        return len(exc.partial) == 0
    return isinstance(exc, (BrokenPipeError, ConnectionResetError))


async def _prove_on(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, route: Route,
                    peer_public_key: str, peer_install_id: str, grant_id: str) -> bool:
    nonce = os.urandom(16)
    body = {"nonce": _b64url(nonce), **({"grant_id": grant_id} if grant_id else {}), **({"route": route.tag} if route.tag else {})}
    reply = await peer_http.exchange(reader, writer, "POST", f"{API}/prove", body=body, keep_alive=True)
    if reply.status_code != 200:
        raise PeerUnreachable(f"prove answered http_{reply.status_code}", hard=reply.status_code == 404)
    try:
        data = reply.json()
        return (data.get("install_id") == peer_install_id
                and peer_prove.verify(peer_public_key, nonce, peer_install_id, data.get("signature"), route.tag))
    except (ValueError, AttributeError):
        return False


async def _connected(route: Route, timeout: float, action: Callable[[Any, Any], Awaitable[Any]]) -> Any:
    async def run() -> Any:
        reader, writer = await peer_http.open_connection(route.kind, route.target)
        try:
            return await action(reader, writer)
        finally:
            _close_writer(writer)

    try:
        return await asyncio.wait_for(run(), timeout)
    except asyncio.TimeoutError:
        raise PeerUnreachable("timeout") from None
    except (peer_http.ReplyTooLarge, ValueError, asyncio.IncompleteReadError) as exc:
        raise PeerUnreachable(f"bad answer ({type(exc).__name__})", hard=True) from None
    except OSError as exc:
        raise PeerUnreachable(f"refused ({type(exc).__name__})", hard=True) from None


async def prove_route(route: Route, peer_public_key: str, peer_install_id: str, *, grant_id: str = "",
                      timeout: float = REQUEST_TIMEOUT) -> bool:
    return await _connected(route, timeout, lambda r, w: _prove_on(r, w, route, peer_public_key, peer_install_id, grant_id))


class PeerClient:

    def __init__(self, route: Route, *, grant_id: str, peer_install_id: str, sign: Callable[[bytes], str],
                 peer_public_key: Optional[str] = None, timeout: float = REQUEST_TIMEOUT, clock: Callable[[], float] = time.time,
                 max_connections: int = MAX_CONCURRENT_CHANNELS, idle_ttl: float = DEFAULT_IDLE_TTL,
                 churn_warn_threshold: int = CHURN_WARN_THRESHOLD) -> None:
        self.route, self._grant, self._peer, self._sign = route, grant_id, peer_install_id, sign
        self._timeout, self._clock, self._pinned, self._proven = timeout, clock, peer_public_key, False
        self._token: Optional[str] = None
        self._expires = 0.0
        self._max_connections = max(1, int(max_connections))
        self._idle_ttl = max(0.0, float(idle_ttl))
        self._churn_warn_threshold = max(1, int(churn_warn_threshold))
        self._sem = asyncio.Semaphore(self._max_connections)
        self._idle: List[_PooledConn] = []
        self._active = 0
        self._opens = 0
        self._reuses = 0
        self._open_times: Deque[float] = deque()
        self._last_churn_warn = -CHURN_WINDOW_SECONDS
        self._closed = False

    def __del__(self) -> None:
        for entry in self._idle:
            _close_writer(entry.writer)
        self._idle.clear()

    async def __aenter__(self) -> "PeerClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    @property
    def grant_id(self) -> str:
        return self._grant

    def pool_stats(self) -> Dict[str, int]:
        now = self._clock()
        self._prune_open_window(now)
        return {
            "opens": self._opens,
            "reuses": self._reuses,
            "active": self._active,
            "idle": len(self._idle),
            "max_connections": self._max_connections,
            "opens_in_window": len(self._open_times),
        }

    def _prune_open_window(self, now: float) -> None:
        cutoff = now - CHURN_WINDOW_SECONDS
        while self._open_times and self._open_times[0] < cutoff:
            self._open_times.popleft()

    def _note_open(self) -> None:
        now = self._clock()
        self._opens += 1
        self._open_times.append(now)
        self._prune_open_window(now)
        if len(self._open_times) >= self._churn_warn_threshold and now - self._last_churn_warn >= CHURN_WINDOW_SECONDS:
            self._last_churn_warn = now
            logger.warning(
                "peer_client_high_connection_churn",
                peer=self._peer[:8],
                route_kind=self.route.kind,
                opens_60s=len(self._open_times),
                total_opens=self._opens,
                total_reuses=self._reuses,
                active=self._active,
                idle=len(self._idle),
            )

    def _pop_idle(self) -> Optional[_PooledConn]:
        now = self._clock()
        while self._idle:
            entry = self._idle.pop()
            expired = self._idle_ttl > 0 and (now - entry.last_used) > self._idle_ttl
            if expired or entry.writer.is_closing() or entry.reader.at_eof():
                _close_writer(entry.writer)
                continue
            return entry
        return None

    def _return_idle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if (self._closed or writer.is_closing() or reader.at_eof()
                or len(self._idle) >= self._max_connections):
            _close_writer(writer)
            return
        self._idle.append(_PooledConn(reader=reader, writer=writer, last_used=self._clock()))

    async def close(self) -> None:
        self._closed = True
        entries, self._idle = self._idle, []
        for entry in entries:
            _close_writer(entry.writer)
        for entry in entries:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(entry.writer.wait_closed(), timeout=0.5)

    async def _run_pooled_unix(
        self,
        timeout: float,
        action: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[Tuple[Any, bool]]],
    ) -> Any:
        deadline = asyncio.get_running_loop().time() + timeout

        async def _execute() -> Any:
            await self._sem.acquire()
            self._active += 1
            try:
                entry = self._pop_idle()
                reused = entry is not None
                if entry is not None:
                    reader, writer = entry.reader, entry.writer
                    self._reuses += 1
                else:
                    self._note_open()
                    reader, writer = await peer_http.open_connection(self.route.kind, self.route.target)

                try:
                    result, reusable = await action(reader, writer)
                except BaseException as exc:
                    _close_writer(writer)
                    if reused and _is_stale_reuse_error(exc) and not self._closed:
                        self._note_open()
                        reader, writer = await peer_http.open_connection(self.route.kind, self.route.target)
                        try:
                            result, reusable = await action(reader, writer)
                        except BaseException:
                            _close_writer(writer)
                            raise
                    else:
                        raise

                if reusable:
                    self._return_idle(reader, writer)
                else:
                    _close_writer(writer)
                return result
            finally:
                self._active -= 1
                self._sem.release()

        remaining = max(0.001, deadline - asyncio.get_running_loop().time())
        try:
            return await asyncio.wait_for(_execute(), remaining)
        except asyncio.TimeoutError:
            raise PeerUnreachable("timeout") from None
        except (peer_http.ReplyTooLarge, ValueError, asyncio.IncompleteReadError) as exc:
            raise PeerUnreachable(f"bad answer ({type(exc).__name__})", hard=True) from None
        except OSError as exc:
            raise PeerUnreachable(f"refused ({type(exc).__name__})", hard=True) from None

    async def _prove_unix_pooled(self) -> bool:
        assert self._pinned is not None

        async def _do(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> Tuple[bool, bool]:
            ok = await _prove_on(reader, writer, self.route, self._pinned, self._peer, self._grant)
            return ok, ok

        return await self._run_pooled_unix(self._timeout, _do)

    async def _send(self, method: str, path: str, token: Optional[str], body: Any,
                    timeout: Optional[float] = None, max_body: int = peer_http.MAX_BODY,
                    content: Optional[bytes] = None, headers: Optional[Dict[str, str]] = None) -> peer_http.Reply:
        limit = timeout or self._timeout
        if self.route.kind != "tcp":
            async def _do(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> Tuple[peer_http.Reply, bool]:
                reply = await peer_http.exchange(
                    reader, writer, method, path, token=token, body=body, keep_alive=True,
                    max_body=max_body, content=content, headers=headers)
                return reply, peer_http.is_reusable(reply)

            return await self._run_pooled_unix(limit, _do)

        async def bound(reader: Any, writer: Any) -> peer_http.Reply:
            if self._pinned is None or not self.route.tag:
                raise PeerRefused("identity_changed")
            if not await _prove_on(reader, writer, self.route, self._pinned, self._peer, self._grant):
                raise PeerRefused("identity_changed")
            return await peer_http.exchange(reader, writer, method, path, token=token, body=body, max_body=max_body,
                                            content=content, headers=headers)

        async with self._sem:
            self._active += 1
            try:
                self._note_open()
                return await _connected(self.route, limit * 2, bound)
            finally:
                self._active -= 1

    async def _mint(self) -> str:
        if self._pinned is not None and not self._proven and self.route.kind != "tcp":
            if not await self._prove_unix_pooled():
                raise PeerRefused("identity_changed")
            self._proven = True
        ts, nonce = int(self._clock()), os.urandom(16)
        signature = self._sign(peer_token.challenge_message(self._grant, self._peer, ts, nonce))
        response = await self._send("POST", f"{API}/token", None, {
            "grant_id": self._grant, "ts": ts, "nonce": _b64url(nonce), "signature": signature})
        if response.status_code in (401, 403):
            raise PeerRefused("grant_invalid")
        if response.status_code != 200:
            raise PeerRefused(f"http_{response.status_code}")
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("token answer is not an object")
            if data.get("install_id") != self._peer:
                raise PeerRefused("identity_changed")
            token = str(data["token"])
            expires = self._clock() + float(data.get("expires_in", peer_token.TOKEN_TTL_SECONDS))
        except (ValueError, KeyError, TypeError):
            raise PeerRefused("bad_answer") from None
        self._token, self._expires = token, expires
        return self._token

    async def bearer(self, force: bool = False) -> str:
        if force or self._token is None or self._clock() >= self._expires - REFRESH_MARGIN:
            return await self._mint()
        return self._token

    async def proven_socket(self) -> socket.socket:
        async def bound(reader: Any, writer: Any) -> socket.socket:
            if self._pinned is None or not self.route.tag:
                raise PeerRefused("identity_changed")
            if not await _prove_on(reader, writer, self.route, self._pinned, self._peer, self._grant):
                raise PeerRefused("identity_changed")
            return socket.socket(fileno=os.dup(writer.get_extra_info("socket").fileno()))

        return await _connected(self.route, self._timeout * 2, bound)

    async def request(self, method: str, path: str, *, json: Any = None, timeout: Optional[float] = None,
                      max_body: int = peer_http.MAX_BODY, content: Optional[bytes] = None,
                      headers: Optional[Dict[str, str]] = None) -> peer_http.Reply:
        token = self._token if self._clock() < self._expires - REFRESH_MARGIN else await self._mint()
        response = await self._send(method, _url(path), token, json, timeout, max_body, content, headers)
        if response.status_code == 401:
            response = await self._send(method, _url(path), await self._mint(), json, timeout, max_body, content, headers)
        return response

    async def public(self, method: str, path: str, *, json: Any = None) -> peer_http.Reply:
        return await self._send(method, _url(path), None, json)


def hello_ok(data: dict, peer_install_id: str) -> Optional[str]:
    if data.get("install_id") != peer_install_id:
        return "identity_changed"
    if data.get("protocol") != PROTOCOL_MAJOR:
        return "incompatible"
    return None
