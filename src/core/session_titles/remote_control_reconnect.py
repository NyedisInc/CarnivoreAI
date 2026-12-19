
from __future__ import annotations

import asyncio
import time
from typing import Callable, Optional

import structlog

from src.core.attention.evidence import STATE_DONE_IDLE
from src.core.session_titles import remote_control_dialog as dialog
from src.core.session_titles import remote_control_screen as screen
from src.core.session_titles.live_rename import (
    MIN_ATTEMPT_INTERVAL_SECONDS,
    PENDING_TTL_SECONDS,
    SOURCE_BROWSER,
    SOURCE_RETRY,
    LiveRenameFailed,
    LiveRenameNotReady,
    LiveRenameRefusedName,
    LiveRenameUnreachable,
    sanitize_rename_name,
)
from src.core.session_titles.remote_control_book import (  # noqa: F401
    RECONNECTS,
    STAGE_CONNECT,
    STAGE_START,
    PendingReconnect,
    ReconnectBook,
)
from src.core.session_titles.remote_control_ports import (  # noqa: F401
    KEY_ENTER,
    KEY_ESCAPE,
    KEY_UP,
    RC_COMMAND,
    SCREEN_POLL_SECONDS,
    SCREEN_WAIT_SECONDS,
    ReconnectPorts,
)
from src.core.session_titles.transcript_accounts import ACCOUNTS_MULTIPLE, ACCOUNTS_SINGLE

logger = structlog.get_logger()

OWNER_SOURCES = frozenset({SOURCE_BROWSER, SOURCE_RETRY})
START_TTL_SECONDS: float = 15 * 60.0
STEP_TIMEOUT_SECONDS: float = 120.0
ACTIVE_WAIT_SECONDS: float = 10.0
DIALOG_HOLD_SECONDS: float = 30.0
MAX_CONNECT_ATTEMPTS: int = 5
DISCONNECT_CONFIRM_SECONDS: float = 90.0
LATE_DIALOG_WATCH_SECONDS: float = 60.0

REQ_NOT_OWNER: str = "not_owner_rename"
REQ_BAD_NAME: str = "bad_name"
REQ_SAME_NAME: str = "same_name"
REQ_NOT_CONNECTED: str = "not_connected"
REQ_ONE_ACCOUNT: str = "one_account"
REQ_ACCOUNTS_UNKNOWN: str = "accounts_unknown"
REQ_UPDATED: str = "pending_name_updated"
STEP_NONE: str = "none"
STEP_NOT_DUE: str = "not_due"
STEP_WAITING: str = "waiting"
STEP_DONE: str = "done"
STEP_STOPPED: str = "stopped"
STEP_EXPIRED: str = "expired"

_TYPED, _WAIT, _GONE, _FAILED = "typed", "wait", "gone", "failed"
_PRESSED: str = "pressed"


class Reconnector:

    def __init__(self, ports: ReconnectPorts, book: ReconnectBook = RECONNECTS, *,
                 clock: Callable[[], float] = time.time) -> None:
        self._ports, self._book, self._clock = ports, book, clock

    async def request(self, session_id: str, name: str, *, previous_name: Optional[str], source: str) -> str:
        if source not in OWNER_SOURCES:
            return REQ_NOT_OWNER
        try:
            clean = sanitize_rename_name(name)
        except LiveRenameRefusedName:
            return REQ_BAD_NAME
        if (previous_name or "").strip() == clean or self._book.ledger.get(session_id) == clean:
            logger.info("rc_reconnect_skipped", session_id=session_id, reason=REQ_SAME_NAME)
            return REQ_SAME_NAME
        waiting = self._book.pending.get(session_id)
        if waiting is not None:
            waiting.name = clean
            if waiting.stage == STAGE_CONNECT:
                await self._persist()
            return REQ_UPDATED
        readable, bridge = await self._ports.bridge(session_id)
        if not readable or not bridge:
            return REQ_NOT_CONNECTED
        accounts = await self._ports.accounts(session_id)
        if accounts != ACCOUNTS_MULTIPLE:
            reason = REQ_ONE_ACCOUNT if accounts == ACCOUNTS_SINGLE else REQ_ACCOUNTS_UNKNOWN
            logger.info("rc_reconnect_skipped", session_id=session_id, reason=reason)
            return reason
        self._book.late_watch.pop(session_id, None)
        self._book.pending[session_id] = PendingReconnect(session_id, clean, STAGE_START, self._clock(), bridge)
        logger.info("rc_reconnect_queued", session_id=session_id, name=clean)
        return await self.step(session_id)

    def wants_attempt(self, session_id: str, *, state: str, stale: bool = False) -> bool:
        pending = self._book.pending.get(session_id)
        if pending is None or pending.in_flight or stale or state != STATE_DONE_IDLE:
            return False
        if pending.last_attempt is not None and self._clock() - pending.last_attempt < MIN_ATTEMPT_INTERVAL_SECONDS:
            return False
        return not self._ports.typed_recently(session_id)

    async def sweep(self, session_id: str) -> bool:
        until = self._book.late_watch.get(session_id)
        if until is None or self._running(session_id):
            return False
        if self._clock() > until:
            self._book.late_watch.pop(session_id, None)
            return False
        if not screen.dialog_on_screen(await self._ports.capture(session_id)) or self._running(session_id):
            return False
        logger.warning("rc_reconnect_late_dialog", session_id=session_id, note="closing the dialog our own command opened")
        await dialog.close_dialog(self._ports, session_id)
        return True

    def _running(self, session_id: str) -> bool:
        pending = self._book.pending.get(session_id)
        return pending is not None and pending.in_flight

    def _arm_watch(self, session_id: str) -> None:
        self._book.late_watch[session_id] = self._clock() + LATE_DIALOG_WATCH_SECONDS

    async def step(self, session_id: str) -> str:
        pending = self._book.pending.get(session_id)
        if pending is None or pending.in_flight:
            return STEP_NONE
        now = self._clock()
        if await self._expired(pending, now):
            return STEP_EXPIRED
        if pending.last_attempt is not None and now - pending.last_attempt < MIN_ATTEMPT_INTERVAL_SECONDS:
            return STEP_NOT_DUE
        pending.in_flight, pending.last_attempt = True, now
        try:
            return await asyncio.wait_for(self._run(pending), timeout=STEP_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            return self._timed_out(pending)
        finally:
            pending.in_flight = False

    async def _persist(self) -> None:
        await asyncio.to_thread(self._book.save)

    async def _end(self, pending: PendingReconnect) -> None:
        if self._book.pending.get(pending.session_id) is pending:
            self._book.pending.pop(pending.session_id, None)
        await self._persist()

    async def _expired(self, pending: PendingReconnect, now: float) -> bool:
        limit = PENDING_TTL_SECONDS if pending.stage == STAGE_CONNECT else START_TTL_SECONDS
        if now - pending.queued_at <= limit:
            return False
        await self._end(pending)
        level = logger.error if pending.stage == STAGE_CONNECT else logger.info
        level("rc_reconnect_expired", session_id=pending.session_id, stage=pending.stage,
              note="the session is disconnected from claude.ai; /remote-control <name> reconnects it" if pending.stage == STAGE_CONNECT
              else "nothing was changed")
        return True

    def _timed_out(self, pending: PendingReconnect) -> str:
        if pending.stage == STAGE_CONNECT:
            logger.warning("rc_reconnect_step_timed_out", session_id=pending.session_id, stage=pending.stage,
                           note="stays pending; the next idle pass tries again")
            return STEP_WAITING
        self._book.pending.pop(pending.session_id, None)
        logger.warning("rc_reconnect_step_timed_out", session_id=pending.session_id, stage=pending.stage,
                       note="dropped: the pane's state is not known, no key is pressed blind")
        return STEP_STOPPED

    async def _run(self, pending: PendingReconnect) -> str:
        if pending.stage == STAGE_START:
            outcome = await self._start(pending)
            if outcome != STEP_WAITING or pending.stage != STAGE_CONNECT:
                return outcome
        return await self._connect(pending)

    async def _start(self, pending: PendingReconnect) -> str:
        sid = pending.session_id
        readable, bridge = await self._ports.bridge(sid)
        if not readable or not bridge:
            return self._stop(pending, "no_longer_connected")
        walked = await self._open_and_walk(pending)
        if walked == _WAIT:
            return STEP_WAITING
        if walked != _PRESSED:
            return self._stop(pending, walked)
        pending.stage, pending.last_attempt, pending.enter_at = STAGE_CONNECT, None, self._clock()
        pending.old_pid = await self._ports.pid(sid)
        await self._persist()
        logger.info("rc_reconnect_enter_pressed", session_id=sid, note="the job is in the connect stage from here")
        await self._await_registry(sid, lambda bridge: not bridge or bridge != pending.old_bridge, SCREEN_WAIT_SECONDS)
        return STEP_WAITING

    async def _open_and_walk(self, pending: PendingReconnect) -> str:
        sid = pending.session_id
        try:
            async with asyncio.timeout(DIALOG_HOLD_SECONDS):
                async with self._ports.hold(sid) as held:
                    if not held:
                        return _WAIT
                    typed = await self._type(pending, RC_COMMAND)
                    if typed != _TYPED:
                        return _WAIT if typed == _WAIT else f"open_{typed}"
                    self._arm_watch(sid)
                    shown, _capture = await dialog.await_screen(self._ports, sid, screen.dialog_on_screen, SCREEN_WAIT_SECONDS)
                    if shown and await dialog.walk_to_disconnect(self._ports, sid):
                        return _PRESSED
                    await dialog.close_dialog(self._ports, sid)
                    return "unexpected_screen" if shown else "no_dialog_after_command"
        except TimeoutError:
            logger.warning("rc_reconnect_hold_timed_out", session_id=sid, limit_seconds=DIALOG_HOLD_SECONDS)
            await dialog.close_dialog(self._ports, sid)
            return "hold_timed_out"

    async def _await_registry(self, sid: str, wanted: Callable[[Optional[str]], bool], timeout: float) -> bool:
        waited = 0.0
        while True:
            readable, bridge = await self._ports.bridge(sid)
            if readable and wanted(bridge):
                return True
            if waited >= timeout:
                return False
            await self._ports.sleep(SCREEN_POLL_SECONDS)
            waited += SCREEN_POLL_SECONDS

    async def _connect(self, pending: PendingReconnect) -> str:
        sid, now = pending.session_id, self._clock()
        readable, bridge = await self._ports.bridge(sid)
        if not readable:
            return STEP_WAITING
        if pending.old_pid is not None:
            pid = await self._ports.pid(sid)
            if pid is not None and pid != pending.old_pid:
                await self._end(pending)
                logger.warning("rc_reconnect_abandoned", session_id=sid, reason="claude_restarted",
                               note="a new claude process decides its own Remote Control")
                return STEP_STOPPED
        if bridge and bridge != pending.old_bridge:
            logger.info("rc_reconnect_already_connected", session_id=sid)
            return await self._finish(pending)
        if bridge:
            if now - (pending.enter_at or now) > DISCONNECT_CONFIRM_SECONDS:
                await self._end(pending)
                logger.warning("rc_reconnect_disconnect_not_seen", session_id=sid,
                               note="the registry still shows the old connection; nothing was lost, the rename stays local")
                return STEP_STOPPED
            return STEP_WAITING
        if pending.attempts >= MAX_CONNECT_ATTEMPTS:
            return await self._give_up(pending, "attempts_exhausted")
        pending.attempts += 1
        pending.typed_name = pending.name
        typed = await self._type(pending, f"{RC_COMMAND} {pending.typed_name}")
        if typed == _WAIT:
            pending.attempts -= 1
            return STEP_WAITING
        if typed == _GONE:
            return await self._give_up(pending, typed)
        if typed != _TYPED:
            await dialog.close_dialog(self._ports, sid)
            return STEP_WAITING
        self._arm_watch(sid)
        connected = await self._await_registry(sid, lambda current: bool(current) and current != pending.old_bridge, ACTIVE_WAIT_SECONDS)
        if screen.dialog_on_screen(await self._ports.capture(sid)):
            await dialog.close_dialog(self._ports, sid)
            logger.warning("rc_reconnect_dialog_after_connect", session_id=sid,
                           note="the session was already connected; the dialog was closed")
        if connected:
            return await self._finish(pending)
        logger.warning("rc_reconnect_unverified", session_id=sid, attempt=pending.attempts,
                       note="typed; the registry shows no new connection yet, the next pass checks again")
        return STEP_WAITING

    async def _give_up(self, pending: PendingReconnect, reason: str) -> str:
        await self._end(pending)
        logger.error("rc_reconnect_left_disconnected", session_id=pending.session_id, reason=reason, attempts=pending.attempts,
                     note="the session is disconnected from claude.ai; /remote-control <name> reconnects it")
        return STEP_STOPPED

    async def _finish(self, pending: PendingReconnect) -> str:
        sid = pending.session_id
        typed = pending.typed_name or pending.name
        self._book.ledger[sid] = typed
        self._book.late_watch.pop(sid, None)
        await self._end(pending)
        logger.info("rc_reconnect_done", session_id=sid, name=typed)
        if pending.name == typed:
            return STEP_DONE
        readable, bridge = await self._ports.bridge(sid)
        if not readable or not bridge:
            return STEP_DONE
        self._book.pending[sid] = PendingReconnect(sid, pending.name, STAGE_START, self._clock(), bridge)
        logger.info("rc_reconnect_requeued", session_id=sid, name=pending.name, typed=typed,
                    note="the owner renamed again while the connect ran")
        return STEP_WAITING

    def _stop(self, pending: PendingReconnect, reason: str) -> str:
        self._book.pending.pop(pending.session_id, None)
        logger.warning("rc_reconnect_stopped", session_id=pending.session_id, stage=pending.stage, reason=reason)
        return STEP_STOPPED

    async def _type(self, pending: PendingReconnect, text: str) -> str:
        try:
            await self._ports.type_command(pending.session_id, text)
        except LiveRenameNotReady as refused:
            logger.debug("rc_reconnect_waiting", session_id=pending.session_id, stage=pending.stage, code=refused.code)
            return _WAIT
        except LiveRenameUnreachable as unreachable:
            logger.warning("rc_reconnect_unreachable", session_id=pending.session_id, code=unreachable.code)
            return _GONE
        except LiveRenameFailed as failed:
            logger.warning("rc_reconnect_send_failed", session_id=pending.session_id, code=failed.code)
            return _FAILED
        return _TYPED
