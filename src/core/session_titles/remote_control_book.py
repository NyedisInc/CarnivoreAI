
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

import structlog

from src.core.session_titles import remote_control_marker as marker
from src.core.session_titles.live_rename import PENDING_TTL_SECONDS, LiveRenameRefusedName, sanitize_rename_name

logger = structlog.get_logger()

STAGE_START: str = "start"
STAGE_CONNECT: str = "connect"



@dataclass
class PendingReconnect:

    session_id: str
    name: str
    stage: str
    queued_at: float
    old_bridge: Optional[str]
    last_attempt: Optional[float] = None
    in_flight: bool = False
    old_pid: Optional[int] = None
    enter_at: Optional[float] = None
    attempts: int = 0
    typed_name: Optional[str] = None


class ReconnectBook:

    def __init__(self, *, read: Optional[Callable[[], Dict[str, Dict[str, Any]]]] = None,
                 write: Optional[Callable[[Dict[str, Dict[str, Any]]], Any]] = None) -> None:
        self.pending: Dict[str, PendingReconnect] = {}
        self.ledger: Dict[str, str] = {}
        self.late_watch: Dict[str, float] = {}
        self.restored: bool = False
        self._read, self._write = read, write

    def queue_connect(self, session_id: str, name: str, *, now: float) -> bool:
        try:
            clean = sanitize_rename_name(name)
        except LiveRenameRefusedName:
            return False
        if session_id in self.pending:
            return False
        self.pending[session_id] = PendingReconnect(session_id, clean, STAGE_CONNECT, now, None)
        self.save()
        logger.info("rc_reconnect_queued", session_id=session_id, name=clean, stage=STAGE_CONNECT, source="account_copy")
        return True

    def forget(self, session_id: str) -> None:
        had = self.pending.pop(session_id, None)
        self.ledger.pop(session_id, None)
        self.late_watch.pop(session_id, None)
        if had is not None:
            self.save()

    def save(self) -> None:
        if self._write is None:
            return
        entries = {sid: {"name": p.name, "old_bridge": p.old_bridge, "pid": p.old_pid, "queued_at": p.queued_at}
                   for sid, p in self.pending.items() if p.stage == STAGE_CONNECT}
        self._write(entries)

    async def restore(self, now: float) -> int:
        self.restored = True
        if self._read is None:
            return 0
        count = 0
        for sid, entry in (await asyncio.to_thread(self._read)).items():
            queued_at = entry.get("queued_at")
            name = entry.get("name")
            if sid in self.pending or not isinstance(name, str) or not isinstance(queued_at, (int, float)):
                continue
            if now - queued_at > PENDING_TTL_SECONDS:
                continue
            pid = entry.get("pid")
            self.pending[sid] = PendingReconnect(
                sid, name, STAGE_CONNECT, float(queued_at), entry.get("old_bridge"), old_pid=pid if isinstance(pid, int) else None,
                enter_at=float(queued_at))
            count += 1
        if count:
            logger.info("rc_reconnect_restored", sessions=count, note="a connect left pending by a restart runs on the next idle pass")
        return count


RECONNECTS: ReconnectBook = ReconnectBook(read=marker.read_entries, write=marker.write_entries)
