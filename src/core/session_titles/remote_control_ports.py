
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import AsyncContextManager, AsyncIterator, Awaitable, Callable, Optional, Tuple

RC_COMMAND: str = "/remote-control"
KEY_UP: bytes = b"\x1b[A"
KEY_ENTER: bytes = b"\r"
KEY_ESCAPE: bytes = b"\x1b"
SCREEN_WAIT_SECONDS: float = 6.0
SCREEN_POLL_SECONDS: float = 0.25
MAX_KEY_PRESSES: int = 6
CLOSE_ATTEMPTS: int = 3

CaptureFn = Callable[[str], Awaitable[Optional[str]]]
TypeFn = Callable[[str, str], Awaitable[None]]
PressFn = Callable[[str, bytes, Callable[[Optional[str]], bool]], Awaitable[bool]]
BridgeFn = Callable[[str], Awaitable[Tuple[bool, Optional[str]]]]
AccountsFn = Callable[[str], Awaitable[str]]
PidFn = Callable[[str], Awaitable[Optional[int]]]
TypedRecentlyFn = Callable[[str], bool]


@asynccontextmanager
async def no_hold(session_id: str) -> AsyncIterator[bool]:
    yield True


async def unknown_pid(session_id: str) -> Optional[int]:
    return None


@dataclass(frozen=True)
class ReconnectPorts:

    capture: CaptureFn
    type_command: TypeFn
    press: PressFn
    bridge: BridgeFn
    accounts: AccountsFn
    typed_recently: TypedRecentlyFn = lambda session_id: False
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    pid: PidFn = unknown_pid
    hold: Callable[[str], AsyncContextManager[bool]] = no_hold
