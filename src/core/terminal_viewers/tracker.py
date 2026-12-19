
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Dict, Hashable, List, Optional, Tuple

from src.core.terminal_viewers.device import DeviceInfo

MAX_VIEWERS_PER_SESSION = 32
MAX_SESSIONS = 256


@dataclass(frozen=True)
class Viewer:

    client_id: Optional[str]
    device_id: Optional[str]
    info: DeviceInfo
    peer_label: Optional[str] = None
    phone_link: bool = False
    can_type: bool = True


@dataclass(frozen=True)
class SessionViewers:

    open: Tuple[Viewer, ...]
    last_input: Optional[Tuple[Viewer, float, bool]]


class _Session:

    __slots__ = ("windows", "typist", "typed_at")

    def __init__(self) -> None:
        self.windows: Dict[Hashable, Viewer] = {}
        self.typist: Optional[Tuple[Hashable, Viewer]] = None
        self.typed_at: float = 0.0


class ViewerTracker:

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._sessions: "OrderedDict[str, _Session]" = OrderedDict()

    def _session(self, session_id: str) -> _Session:
        record = self._sessions.get(session_id)
        if record is None:
            record = self._sessions[session_id] = _Session()
            while len(self._sessions) > MAX_SESSIONS:
                self._sessions.popitem(last=False)
        self._sessions.move_to_end(session_id)
        return record

    def register(self, session_id: str, key: Hashable, viewer: Viewer) -> None:
        windows = self._session(session_id).windows
        windows[key] = viewer
        while len(windows) > MAX_VIEWERS_PER_SESSION:
            windows.pop(next(iter(windows)))

    def unregister(self, session_id: str, key: Hashable) -> None:
        record = self._sessions.get(session_id)
        if record is not None:
            record.windows.pop(key, None)

    def note_input(self, session_id: str, key: Hashable) -> None:
        record = self._sessions.get(session_id)
        viewer = record.windows.get(key) if record is not None else None
        if record is not None and viewer is not None:
            record.typist, record.typed_at = (key, viewer), self._clock()
            self._sessions.move_to_end(session_id)

    def snapshot(self, session_id: str) -> SessionViewers:
        record = self._sessions.get(session_id)
        if record is None:
            return SessionViewers(open=(), last_input=None)
        last: Optional[Tuple[Viewer, float, bool]] = None
        if record.typist is not None:
            key, viewer = record.typist
            last = (viewer, max(0.0, self._clock() - record.typed_at), key in record.windows)
        return SessionViewers(open=tuple(record.windows.values()), last_input=last)

    def forget(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def sessions(self) -> List[str]:
        return list(self._sessions)


TRACKER = ViewerTracker()
