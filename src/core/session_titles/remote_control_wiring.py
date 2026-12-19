
from __future__ import annotations

import asyncio
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable, Coroutine, Optional, Protocol, Set, Tuple

import structlog

from src.core.bookmarks.errors import TranscriptUnavailable
from src.core.session_titles.live_rename import PendingLiveRename
from src.core.session_titles.remote_control_ports import KEY_ESCAPE, ReconnectPorts
from src.core.session_titles.remote_control_reconnect import Reconnector
from src.core.session_titles.transcript_accounts import ACCOUNTS_UNKNOWN, accounts_verdict

logger = structlog.get_logger()

SpawnFn = Callable[[Coroutine[Any, Any, Any]], bool]
HOLD_ACQUIRE_SECONDS: float = 20.0
_HELD: Set[str] = set()


class Registry(Protocol):

    def get_session(self, session_id: str) -> Optional[Any]:
        pass

    def get_backend(self, session_id: str) -> Optional[Any]:
        pass


def _record(registry: Registry, session_id: str) -> Any:
    from src.core.attention.registry_index import registry_for_session  # noqa: PLC0415

    session = registry.get_session(session_id)
    tmux_name = getattr(session, "tmux_session", None)
    return registry_for_session(tmux_name=tmux_name) if tmux_name else None


def read_bridge(registry: Registry, session_id: str) -> Tuple[bool, Optional[str]]:
    record = _record(registry, session_id)
    if record is None or not record.known:
        return False, None
    return True, record.bridge_session_id


def read_pid(registry: Registry, session_id: str) -> Optional[int]:
    record = _record(registry, session_id)
    return record.pid if record is not None and record.known else None


def read_accounts(registry: Registry, session_id: str) -> str:
    from src.core.bookmarks.locate import find_transcript  # noqa: PLC0415

    record = _record(registry, session_id)
    session = registry.get_session(session_id)
    if record is None or not record.known or not record.session_uuid or session is None:
        return ACCOUNTS_UNKNOWN
    working_dir = getattr(session, "working_dir", None)

    def locate(conversation: str) -> Optional[Path]:
        try:
            return find_transcript(conversation, working_dir)
        except TranscriptUnavailable:
            return None

    return accounts_verdict(locate(record.session_uuid), locate)


def build_ports(registry: Registry, *, capture: Callable[[str], Awaitable[Optional[str]]],
                send: Callable[[str, str], Awaitable[None]], typed_recently: Callable[[str], bool]) -> ReconnectPorts:
    from src.core.tmux_one_shot import caller_holds_lock, pane_lock  # noqa: PLC0415

    async def write_key(session_id: str, backend: Any, key: bytes, expect: Callable[[Optional[str]], bool]) -> bool:
        if not expect(await capture(session_id)):
            return False
        try:
            await backend.write(key)
        except RuntimeError as exc:
            logger.warning("rc_reconnect_key_failed", session_id=session_id, error=str(exc))
            return False
        return True

    async def press(session_id: str, key: bytes, expect: Callable[[Optional[str]], bool]) -> bool:
        session, backend = registry.get_session(session_id), registry.get_backend(session_id)
        if session is None or backend is None or (key != KEY_ESCAPE and typed_recently(session_id)):
            return False
        if session_id in _HELD:
            return await write_key(session_id, backend, key, expect)
        async with pane_lock(session.tmux_session):
            return await write_key(session_id, backend, key, expect)

    @asynccontextmanager
    async def hold(session_id: str) -> AsyncIterator[bool]:
        session = registry.get_session(session_id)
        if session is None:
            yield False
            return
        lock = pane_lock(session.tmux_session)
        try:
            await asyncio.wait_for(lock.acquire(), timeout=HOLD_ACQUIRE_SECONDS)
        except asyncio.TimeoutError:
            logger.warning("rc_reconnect_hold_unavailable", session_id=session_id, waited_seconds=HOLD_ACQUIRE_SECONDS)
            yield False
            return
        _HELD.add(session_id)
        try:
            with caller_holds_lock(session.tmux_session):
                yield True
        finally:
            _HELD.discard(session_id)
            lock.release()

    async def bridge(session_id: str) -> Tuple[bool, Optional[str]]:
        return await asyncio.to_thread(read_bridge, registry, session_id)

    async def accounts(session_id: str) -> str:
        return await asyncio.to_thread(read_accounts, registry, session_id)

    async def pid(session_id: str) -> Optional[int]:
        return await asyncio.to_thread(read_pid, registry, session_id)

    return ReconnectPorts(capture=capture, type_command=send, press=press, bridge=bridge, accounts=accounts,
                          typed_recently=typed_recently, pid=pid, hold=hold)


def schedule_after_delivery(reconnector: Reconnector, spawn: SpawnFn, pending: PendingLiveRename,
                            previous_name: Optional[str]) -> None:
    request = reconnector.request(pending.session_id, pending.name, previous_name=previous_name, source=pending.source)
    if not spawn(request):
        request.close()
