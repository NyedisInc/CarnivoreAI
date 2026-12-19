
from __future__ import annotations

import asyncio
import re
import secrets
import time
from typing import Any, Callable, Dict, List, Optional

import structlog

from src.core.session_chat import receipts, states, waiting as waiting_mod
from src.core.session_chat.ports import (
    OFFER_SEND_IT, REASON_LEFT, STOP_BEFORE_ENTER, STOP_NOT_SUBMITTED, STOP_UNKNOWN, ChatRefused, EventFeed, Host, Row, RowStore, Subject,
)
from src.core.session_chat.sender import HOLD_TERMINAL_INPUT, Sender
from src.core.session_chat.switch import require_on
from src.core.session_delivery import port
from src.core.sessions import session_events
from src.core.timeline import subscribe
from src.core.timeline.model import FILE_KEY_MAIN, Kind

log = structlog.get_logger(__name__)

HOOK_KINDS = frozenset({Kind.PROMPT, Kind.QUEUE, Kind.REPLY, Kind.TURN_END, Kind.CONVERSATION_SWITCH})
ROW_ID_PREFIX: str = "cr_"
ROW_ID_BYTES: int = 8
CLIENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
COMMAND_LEADS: str = "/!#"
FAMILY_CLAUDE: str = "claude"
DEFAULT_ROW_LIMIT: int = 200
MAX_ROW_LIMIT: int = 1000

PANE_CHANGED_REASONS = frozenset({"created"})
REASON_RESTARTED: str = "restart_during_send"
REASON_SENT_AGAIN: str = "sent_again"
BOX_STOPS = frozenset({STOP_BEFORE_ENTER, STOP_NOT_SUBMITTED})


def _log_failed_pass(task: "asyncio.Task[None]") -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("session_chat_pass_failed", error_type=type(task.exception()).__name__)


def new_row_id() -> str:
    return ROW_ID_PREFIX + secrets.token_hex(ROW_ID_BYTES)


class ChatService:

    def __init__(self, store: RowStore, feed: EventFeed, host: Host, notify: Callable[[str], None], *,
                 clock: Callable[[], float] = time.time, alerts: Any = None) -> None:
        self.store, self.feed, self.host = store, feed, host
        self._deps = receipts.Deps(store=store, feed=feed, notify=notify)
        self._notify, self._clock = notify, clock
        self.waiting = waiting_mod.Waiting(store, host, notify, clock, *([] if alerts is None else [alerts]))
        self.sender = Sender(store, feed, host, notify, self._deps, clock, waiting=self.waiting)
        self.expiry = waiting_mod.ExpiryTimer(self.waiting, clock, require_on)
        self.outbox = self.sender.outbox
        self.active: set = set()
        self._reading: set = set()
        self._edges: set = set()
        self._again: set = set()
        self._unsubscribe: Optional[Callable[[], None]] = None


    async def rows(self, key: str, limit: int = DEFAULT_ROW_LIMIT, *, kick: bool = True) -> List[Row]:
        require_on()
        subject = await self.host.resolve(key)
        found = await asyncio.to_thread(self.store.recent, subject.session_uuid, max(1, min(int(limit), MAX_ROW_LIMIT)))
        if kick:
            self.kick(subject.session_uuid)
        return found

    async def send(self, key: str, text: str, client_id: Optional[str] = None) -> Row:
        require_on()
        if client_id is not None and not CLIENT_ID_PATTERN.fullmatch(client_id):
            raise ChatRefused("client_id_invalid", "a client id is 1 to 64 letters, digits, dashes or underscores")
        subject = await self.host.resolve(key)
        clean = self._check_sendable(subject, text)
        return await self._enqueue(subject.session_uuid, clean, replaces=None, client_id=client_id)

    async def press_key(self, key: str, name: str) -> Dict[str, Any]:
        return await self.host.press_key(key, name)

    async def leave_it(self, row_id: str) -> Row:
        row = await self._owned_row(row_id)
        async with self._deps.lock_for(row["session_uuid"]):
            row = await self._owned_row(row_id)
            fields = self._leave_fields(row)
            if fields is None:
                raise ChatRefused("not_uncertain", "only a sent, uncertain, queued-in-claude or stalled message can be left alone")
            moved = await asyncio.to_thread(self.store.update, row_id, **fields)
        self._notify(row["session_uuid"])
        self.kick(row["session_uuid"])
        return moved or row

    @staticmethod
    def _leave_fields(row: Row) -> Optional[Dict[str, Any]]:
        if row["state"] == states.UNCERTAIN:
            return {"offer": None, "reason": REASON_LEFT}
        if row["state"] in (states.HELD_BY_CLAUDE, states.SUBMITTED):
            return {"state": states.UNCERTAIN, "offer": None, "reason": REASON_LEFT, "stop_kind": STOP_UNKNOWN}
        if row["state"] == states.QUEUED and row["reason"] == HOLD_TERMINAL_INPUT:
            return {"state": states.FAILED, "offer": None, "reason": REASON_LEFT}
        return None

    async def send_again(self, row_id: str) -> Row:
        row = await self._owned_row(row_id)
        await receipts.reconcile(self._deps, row["session_uuid"])
        row = await self._owned_row(row_id)
        if row["state"] not in states.RESEND_FROM:
            raise ChatRefused("not_resendable" if row["state"] not in states.FOLLOWED else "already_sent",
                              "that message is not waiting for a decision")
        await self._require_box_free(row)
        async with self._deps.lock_for(row["session_uuid"]):
            fresh = await asyncio.to_thread(self.store.supersede_and_insert, row_id, tuple(states.RESEND_FROM), REASON_SENT_AGAIN,
                                            self._new_row(row["session_uuid"], row["body"], replaces=row_id, client_id=None))
        if fresh is None:
            raise ChatRefused("already_sent", "that message was already sent again or answered")
        self._wake(row["session_uuid"])
        return fresh

    async def send_now(self, row_id: str) -> Row:
        row = await self._owned_row(row_id)
        moved = await self.waiting.release(row_id)
        row = await self._owned_row(row_id)
        if not moved:
            if row["state"] == states.SUPERSEDED and row["reason"] == waiting_mod.REASON_DROPPED:
                raise ChatRefused("row_dropped", "that message was dropped")
            if row["state"] not in (states.SENDING, *states.FOLLOWED, states.DELIVERED, states.READ, states.ANSWERED):
                raise ChatRefused("not_waiting", "that message is not waiting to be sent")
            return row
        await self.waiting.withdraw(row_id)
        self._wake(row["session_uuid"])
        self.expiry.arm()
        return row

    async def drop(self, row_id: str) -> Row:
        row = await self._owned_row(row_id)
        moved = await asyncio.to_thread(self.store.set_status, [row_id], states.SUPERSEDED, reason=waiting_mod.REASON_DROPPED, only_from=(states.QUEUED,))
        row = await self._owned_row(row_id)
        if not moved:
            if row["state"] == states.SUPERSEDED and row["reason"] == waiting_mod.REASON_DROPPED:
                return row
            raise ChatRefused("being_sent" if row["state"] == states.SENDING else "not_waiting", "that message can no longer be dropped")
        self.waiting.forget(row_id)
        await self.waiting.withdraw(row_id)
        self._notify(row["session_uuid"])
        try:
            target = await self.host.target(row["session_uuid"])
        except Exception as exc:  # noqa: BLE001
            log.warning("session_chat_drop_target_unread", error_type=type(exc).__name__)
            if await self.waiting.has_released(row["session_uuid"]):
                self.kick(row["session_uuid"])
            self.expiry.arm()
            return row
        if target is not None and target.asleep and not target.dead:
            await self.waiting.hold_for_owner(row["session_uuid"])
            if await self.waiting.has_released(row["session_uuid"]):
                self.kick(row["session_uuid"])
        else:
            self.kick(row["session_uuid"])
        self.expiry.arm()
        return row

    async def _require_box_free(self, row: Row) -> None:
        target = await self.host.target(row["session_uuid"])
        holds = await self.host.box_holds_body(target.session_id, row["body"]) if target is not None else None
        if holds:
            raise ChatRefused("box_holds_body", "the text is still in the input box; send it from there or clear the box first")
        if holds is None and row["stop_kind"] in BOX_STOPS:
            raise ChatRefused("box_unknown", "cannot tell whether the text is still in the input box")

    async def send_it(self, row_id: str) -> Row:
        row = await self._owned_row(row_id)
        await receipts.reconcile(self._deps, row["session_uuid"])
        row = await self._owned_row(row_id)
        if row["state"] in (states.DELIVERED, states.READ, states.ANSWERED, states.HELD_BY_CLAUDE):
            return row
        if row["state"] != states.UNCERTAIN or row["offer"] != OFFER_SEND_IT:
            raise ChatRefused("offer_unavailable", "there is nothing to send for that message")
        target = await self.host.target(row["session_uuid"])
        if target is None:
            raise ChatRefused("session_not_running", "the session is not running")
        try:
            await self.host.submit_box(target.session_id, row["body"])
        except port.DeliveryRefused as refusal:
            raise ChatRefused(refusal.code, refusal.message) from refusal
        after_send = await self.sender.post_mark(row["session_uuid"], row["conv"])
        async with self._deps.lock_for(row["session_uuid"]):
            won = await asyncio.to_thread(self.store.set_status, [row_id], states.SUBMITTED, reason=None, only_from=(states.UNCERTAIN,))
            if won:
                await asyncio.to_thread(self.store.update, row_id, offer=None, post_mark=after_send)
        self._notify(row["session_uuid"])
        self.kick(row["session_uuid"])
        return await self._owned_row(row_id)


    async def drain(self, session_uuid: str) -> None:
        await self.sender.drain(session_uuid)

    def kick(self, session_uuid: str, *, edge: bool = True) -> None:
        self.active.add(session_uuid)
        if edge:
            self._edges.add(session_uuid)
        if session_uuid in self._reading:
            self._again.add(session_uuid)
            return
        self._reading.add(session_uuid)
        task = asyncio.get_running_loop().create_task(self.refresh(session_uuid))
        task.add_done_callback(_log_failed_pass)

    async def start(self) -> None:
        stuck = await asyncio.to_thread(self.store.sessions_with, frozenset({states.SENDING}))
        for session_uuid in stuck:
            for row in await asyncio.to_thread(self.store.for_session, session_uuid, frozenset({states.SENDING})):
                await asyncio.to_thread(self.store.update, row["id"], state=states.UNCERTAIN, reason=REASON_RESTARTED,
                                        stop_kind=STOP_UNKNOWN)
        if self._unsubscribe is None:
            self._unsubscribe = self._listen()
        await self._follow_waiting()

    async def _follow_waiting(self) -> None:
        await self.waiting.restore()
        self.waiting.settle_soon()
        self.expiry.arm()
        live = frozenset({*states.FOLLOWED, states.QUEUED})
        for session_uuid in await asyncio.to_thread(self.store.sessions_with, live):
            self.kick(session_uuid)

    async def host_stopped(self) -> None:
        try:
            require_on()
        except ChatRefused:
            await self.suspend()
        else:
            self.expiry.stop()

    async def suspend(self) -> None:
        self.expiry.stop()
        await self.waiting.suspend()

    async def on_listing_changed(self, session_uuid: str) -> None:
        try:
            require_on()
        except ChatRefused:
            return
        if await self.waiting.session_listing_changed(session_uuid):
            self.kick(session_uuid)

    async def resume(self) -> None:
        if self._unsubscribe is None:
            self._unsubscribe = self._listen()
        await self._follow_waiting()

    def _listen(self) -> Callable[[], None]:
        from src.plugins.sdk import conversation_events, session_listing_events  # noqa: PLC0415

        loop = asyncio.get_running_loop()
        drop_hook = subscribe.subscribe(HOOK_KINDS, self._on_batch)
        drop_events = session_events.subscribe(self._on_session_event)
        drop_conversation = conversation_events.subscribe(lambda key: loop.call_soon_threadsafe(self._on_conversation_changed, key))
        drop_listing = session_listing_events.subscribe(lambda key: loop.call_soon_threadsafe(self._on_listing_changed, key))

        def drop() -> None:
            drop_hook()
            drop_events()
            drop_conversation()
            drop_listing()
        return drop

    def _on_listing_changed(self, session_uuid: str) -> None:
        asyncio.get_running_loop().create_task(self.on_listing_changed(session_uuid)).add_done_callback(_log_failed_pass)

    def _on_conversation_changed(self, session_uuid: str) -> None:
        if session_uuid in self.active:
            self.kick(session_uuid, edge=True)

    def _on_batch(self, batch: subscribe.TimelineBatch) -> None:
        if batch.file_key == FILE_KEY_MAIN and batch.session_uuid in self.active:
            self.kick(batch.session_uuid, edge=any(event.kind is Kind.TURN_END for event in batch.events))

    async def _on_session_event(self, event: session_events.SessionEvent) -> None:
        if event.session_uuid is None or event.kind not in (session_events.ENDED, session_events.STARTED):
            return
        if event.kind == session_events.STARTED:
            self.waiting.session_started(event.session_uuid)
            if event.reason not in PANE_CHANGED_REASONS:
                return
        try:
            require_on()
        except ChatRefused:
            return
        reason = receipts.REASON_SESSION_ENDED if event.kind == session_events.ENDED else receipts.REASON_SESSION_RESTARTED
        await receipts.mark_session_lost(self._deps, event.session_uuid, reason)
        if event.kind == session_events.ENDED:
            await self.waiting.session_ended(event.session_uuid)
        else:
            await self.on_listing_changed(event.session_uuid)


    async def refresh(self, session_uuid: str) -> None:
        switched_off = False
        try:
            require_on()
            while True:
                self._again.discard(session_uuid)
                await receipts.reconcile(self._deps, session_uuid)
                if session_uuid not in self._again:
                    self._reading.discard(session_uuid)
                    break
            pending = await asyncio.to_thread(self.store.pending, session_uuid)
            edge = session_uuid in self._edges
            self._edges.discard(session_uuid)
            if pending and (edge or not self.sender.is_pane_hold(pending[0]["reason"])):
                self.outbox.wake(session_uuid)
        except ChatRefused:
            switched_off = True
        finally:
            self._reading.discard(session_uuid)
        if switched_off:
            self.active.discard(session_uuid)
            return
        await self.waiting.sync()
        if not await asyncio.to_thread(self.store.for_session, session_uuid, frozenset({*states.FOLLOWED, states.QUEUED, states.SENDING})):
            self.active.discard(session_uuid)

    async def _owned_row(self, row_id: str) -> Row:
        require_on()
        row = await asyncio.to_thread(self.store.get, row_id)
        if row is None:
            raise ChatRefused("row_not_found", "no such message")
        return row

    @staticmethod
    def _check_sendable(subject: Subject, text: str) -> str:
        from src.core.session_one_shot_gate import OneShotRefused, sanitize_body  # noqa: PLC0415

        if subject.family != FAMILY_CLAUDE:
            raise ChatRefused("codex_read_only", "send from the terminal for codex sessions")
        try:
            clean = sanitize_body(text).text
        except OneShotRefused as refusal:
            raise ChatRefused(refusal.code, refusal.message) from refusal
        if clean.lstrip()[:1] in tuple(COMMAND_LEADS):
            raise ChatRefused("command_not_supported", "use the terminal for commands")
        return clean

    @staticmethod
    def _new_row(session_uuid: str, text: str, *, replaces: Optional[str], client_id: Optional[str]) -> Row:
        return {"id": new_row_id(), "session_uuid": session_uuid, "body": text, "state": states.QUEUED, "reason": None, "replaces": replaces,
                "ids": "[]", "after": 0, "attempts": 0, "client_id": client_id}

    def _wake(self, session_uuid: str) -> None:
        self.active.add(session_uuid)
        self.outbox.wake(session_uuid)
        self._notify(session_uuid)

    async def _enqueue(self, session_uuid: str, text: str, *, replaces: Optional[str], client_id: Optional[str] = None) -> Row:
        row, created = await asyncio.to_thread(self.store.insert_once, self._new_row(session_uuid, text, replaces=replaces, client_id=client_id))
        if created:
            self._wake(session_uuid)
            self.expiry.arm()
        return row


def public_row(row: Row) -> Dict[str, Any]:
    keys = ("id", "session_uuid", "body", "state", "reason", "offer", "stop_kind", "bound_event", "replaces", "created_at", "updated_at", "client_id")
    return {key: row.get(key) for key in keys}
