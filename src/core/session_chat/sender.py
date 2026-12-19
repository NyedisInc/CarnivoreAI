
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from typing import Any, Awaitable, Callable, List, Optional

import structlog

from src.core.session_chat import receipts, states, waiting as waiting_mod
from src.core.session_chat.ports import ROW_MISSING, STOP_BEFORE_ENTER, STOP_NOT_SUBMITTED, STOP_UNKNOWN, ChatRefused, EventFeed, Host, Mark, Row, RowStore, Target, WakeFailed, row_blocks_messages
from src.core.session_chat.switch import require_on
from src.core.session_delivery import outbox as outbox_mod, port
from src.core.session_one_shot_gate import OneShotRefused
from src.core.sessions.guarded_paste import PASTE_FAILED

log = structlog.get_logger(__name__)

HOLD_NOT_RUNNING: str = "session_not_running"
HOLD_ASLEEP: str = "asleep_waking"
HOLD_WAKE_REFUSED: str = "asleep_wake_refused"
HOLD_TRANSCRIPT: str = "transcript_unavailable"
HOLD_PREVIOUS_IN_FLIGHT: str = "previous_message_in_flight"
HOLD_TERMINAL_INPUT: str = "waiting_on_terminal_input"
FAIL_DELETED: str = waiting_mod.FAIL_DELETED
REASON_DRAIN_INTERRUPTED: str = "drain_interrupted"
REASON_DELIVERY_FAILED: str = "delivery_failed"
MAX_ATTEMPTS: int = 20
CODE_RETURNED_TO_BOX: str = "returned_to_box"
CODE_NOT_SUBMITTED: str = "paste_not_submitted"
CODE_RECEIVER_CHANGED: str = "receiver_instance_changed"
CODE_WAIT_OVER: str = "chat_wait_over"
CODE_CHECK_UNREAD: str = "chat_check_unread"
LAST_CHECK_SECONDS: float = 3.0
CODES_HELD_HERE = frozenset({"budget_held", CODE_RECEIVER_CHANGED, CODE_CHECK_UNREAD})
CODES_TEXT_MAY_HAVE_LANDED = frozenset({PASTE_FAILED})
OUTCOME_HELD: str = "held"


class Sender:

    def __init__(self, store: RowStore, feed: EventFeed, host: Host, notify: Any, deps: receipts.Deps,
                 clock: Callable[[], float] = time.time, *, waiting: Optional[waiting_mod.Waiting] = None) -> None:
        self.store, self.feed, self.host, self._notify, self._deps, self._clock = store, feed, host, notify, deps, clock
        self.waiting = waiting or waiting_mod.Waiting(store, host, notify, clock)
        self.outbox = outbox_mod.Outbox(self.drain, store, sending=states.SENDING, claimable=(states.QUEUED, outbox_mod.STATUS_HELD))

    async def drain(self, session_uuid: str) -> None:
        try:
            require_on()
            await receipts.reconcile(self._deps, session_uuid)
            await self._drain_rows(session_uuid)
        except ChatRefused:
            return
        if await receipts.reconcile(self._deps, session_uuid) and await asyncio.to_thread(self.store.pending, session_uuid):
            self.outbox.wake(session_uuid)
        await self.waiting.sync()

    def is_pane_hold(self, reason: Optional[str]) -> bool:
        if reason is None:
            return False
        rule = port.REFUSAL_RULES.get((self.host.adapter.name, reason))
        return reason in CODES_HELD_HERE or (rule is not None and rule.disposition == port.DISPOSITION_HELD)

    async def post_mark(self, session_uuid: str, conv: Optional[str]) -> Optional[int]:
        try:
            mark: Mark = await asyncio.to_thread(self.feed.mark, session_uuid)
        except OSError as exc:
            log.warning("session_chat_post_mark_unreadable", session_uuid=session_uuid, error_type=type(exc).__name__)
            return None
        return mark.offset if mark.conv == conv else None


    async def _drain_rows(self, session_uuid: str) -> None:
        while True:
            require_on()
            pending = await asyncio.to_thread(self.store.pending, session_uuid)
            if pending and await self._not_listed(session_uuid):
                return
            if pending and await self._asking_owner(session_uuid):
                return
            pending = await asyncio.to_thread(self.store.pending, session_uuid)
            if not pending or await self._waiting(session_uuid, pending):
                return
            target = await self._target_or_hold(session_uuid, pending)
            if target is None or not await self._send_first(session_uuid, pending[0], target):
                return

    async def _not_listed(self, session_uuid: str) -> bool:
        state = await self.host.row_state(session_uuid)
        if state == ROW_MISSING:
            await self.waiting.end_gone(session_uuid)
        blocked = await self._unsendable(session_uuid, state)
        if blocked:
            await self.waiting.take_down(session_uuid)
        return blocked

    async def _unsendable(self, session_uuid: str, state: Optional[str]) -> bool:
        return await row_blocks_messages(self.host, session_uuid, state)

    async def _asking_owner(self, session_uuid: str) -> bool:
        await self.waiting.mark_expired(session_uuid)
        pending = await asyncio.to_thread(self.store.pending, session_uuid)
        if not pending or not self.waiting.is_expired(pending[0], self._clock()):
            stale = [r for r in pending if r["reason"] == waiting_mod.HOLD_BEHIND_WAITING]
            if stale:
                await self._hold(stale, None)
            return False
        behind = [r for r in pending[1:] if r["reason"] not in (waiting_mod.HOLD_AWAITING_OK, waiting_mod.HOLD_BEHIND_WAITING)]
        if behind:
            await self._hold(behind, waiting_mod.HOLD_BEHIND_WAITING)
        return True

    async def _waiting(self, session_uuid: str, pending: List[Row]) -> bool:
        head = pending[0]
        if int(head.get("attempts") or 0) >= MAX_ATTEMPTS:
            reason = HOLD_TERMINAL_INPUT
        elif await asyncio.to_thread(self.store.for_session, session_uuid, receipts.IN_FLIGHT):
            reason = HOLD_PREVIOUS_IN_FLIGHT
        else:
            return False
        if head["reason"] != reason:
            await self._hold([head], reason)
        return True

    async def _hold(self, rows: List[Row], reason: Optional[str], *, claimed: bool = False) -> None:
        from_states = (states.QUEUED, states.SENDING) if claimed else (states.QUEUED,)
        moved = await asyncio.to_thread(self.store.set_status, [r["id"] for r in rows], outbox_mod.STATUS_HELD, reason=reason, only_from=from_states,
                                        unless_reason=(waiting_mod.HOLD_AWAITING_OK,))
        if claimed and moved:
            self.waiting.on_returned()
        self._notify(rows[0]["session_uuid"])

    async def _target_or_hold(self, session_uuid: str, rows: List[Row], *, claimed: bool = False) -> Optional[Target]:
        target = await self.host.target(session_uuid)
        if target is not None and target.asleep and not target.dead:
            if await self._expired_before_wake(rows, claimed=claimed):
                return None
            await self._hold(rows, HOLD_ASLEEP, claimed=claimed)
            try:
                await self.host.wake(session_uuid)
            except WakeFailed as exc:
                log.warning("session_chat_wake_refused", session_uuid=session_uuid, error=str(exc))
                await self._hold(rows, HOLD_WAKE_REFUSED, claimed=claimed)
                return None
            target = await self.host.target(session_uuid)
            if target is not None and target.asleep:
                await self._hold(rows, HOLD_ASLEEP, claimed=claimed)
                return None
        if target is None:
            if not await self.waiting.end_gone(session_uuid):
                await self._hold(rows, HOLD_NOT_RUNNING, claimed=claimed)
            return None
        if target.dead:
            await self._hold(rows, HOLD_NOT_RUNNING, claimed=claimed)
            return None
        return target

    async def _expired_before_wake(self, rows: List[Row], *, claimed: bool) -> bool:
        fresh = await asyncio.to_thread(self.store.get, rows[0]["id"])
        if fresh is None:
            return False
        if not (self._clock() >= self.waiting.expires_at(fresh) if claimed else self.waiting.is_expired(fresh, self._clock())):
            return False
        await self._hold([fresh], waiting_mod.HOLD_AWAITING_OK, claimed=claimed)
        await self.waiting.announce([fresh])
        return True

    async def _send_first(self, session_uuid: str, row: Row, target: Target) -> bool:
        if not await self._claim(session_uuid, row["id"]):
            return False
        try:
            return await self._attempt(session_uuid, row, target)
        finally:
            await asyncio.shield(self._release_if_sending(session_uuid, row["id"]))

    async def _claim(self, session_uuid: str, row_id: str) -> bool:
        fresh = await asyncio.to_thread(self.store.get, row_id)
        if fresh is None or fresh["state"] != states.QUEUED:
            return False
        if await self._unsendable(session_uuid, await self.host.row_state(session_uuid)):
            return False
        if self.waiting.is_expired(fresh, self._clock()):
            await self.waiting.mark_expired(session_uuid)
            return False
        return bool(await self.outbox.claim([row_id], unless_reason=(waiting_mod.HOLD_AWAITING_OK,)))

    def _last_check(self, row: Row) -> Callable[[], Awaitable[None]]:
        async def verdict() -> Optional[str]:
            fresh = await asyncio.to_thread(self.store.get, row["id"])
            if fresh is None or fresh["state"] != states.SENDING or self._clock() >= self.waiting.expires_at(fresh):
                return "the message waited too long or its session went away while it waited for the pane"
            if await self._unsendable(row["session_uuid"], await self.host.row_state(row["session_uuid"])):
                return "the session was archived while the message waited for the pane"
            return None

        async def check() -> None:
            try:
                why = await asyncio.wait_for(verdict(), LAST_CHECK_SECONDS)
            except Exception as exc:  # noqa: BLE001
                log.warning("session_chat_last_check_unread", error_type=type(exc).__name__)
                raise OneShotRefused(CODE_CHECK_UNREAD, "the message could not be checked just before it was pasted") from exc
            if why is not None:
                raise OneShotRefused(CODE_WAIT_OVER, why)

        return check

    async def _release_if_sending(self, session_uuid: str, row_id: str) -> None:
        current = await asyncio.to_thread(self.store.get, row_id)
        if current is not None and current["state"] == states.SENDING:
            await asyncio.to_thread(self.store.update, row_id, state=states.UNCERTAIN, reason=REASON_DRAIN_INTERRUPTED, stop_kind=STOP_UNKNOWN)
            self._notify(session_uuid)

    async def _attempt(self, session_uuid: str, row: Row, target: Target) -> bool:
        try:
            mark = await asyncio.to_thread(self.feed.mark, session_uuid)
        except OSError as exc:
            log.warning("session_chat_mark_unreadable", session_uuid=session_uuid, error_type=type(exc).__name__)
            await self._hold([row], HOLD_TRANSCRIPT, claimed=True)
            return False
        try:
            await asyncio.to_thread(self.store.update, row["id"], conv=mark.conv, after=mark.offset, after_serial=mark.serial,
                                    sent_at_pos=mark.offset, post_mark=None, pasted_at=self._clock())
        except sqlite3.Error as exc:
            log.warning("session_chat_mark_unstored", session_uuid=session_uuid, error_type=type(exc).__name__)
            await self._hold([row], HOLD_TRANSCRIPT, claimed=True)
            return False
        outcome = await self._paste(row, target, mark)
        if outcome != OUTCOME_HELD:
            await asyncio.to_thread(self.store.update, row["id"], attempts=int(row.get("attempts") or 0) + 1)
        if outcome is not None:
            return False
        self._notify(session_uuid)
        return True

    async def _paste(self, row: Row, target: Target, mark: Mark) -> Optional[str]:
        retried = False
        while True:
            try:
                receipt = await port.deliver(self.host.adapter, target.session_id, port.TextInput(row["body"], last_check=self._last_check(row)))
            except port.DeliveryRefused as refusal:
                if refusal.code == CODE_RECEIVER_CHANGED and not retried:
                    retried = True
                    fresh = await self._target_or_hold(row["session_uuid"], [row], claimed=True)
                    if fresh is None:
                        return OUTCOME_HELD
                    current = await asyncio.to_thread(self.store.get, row["id"])
                    if current is None or (current["state"] != states.SENDING and not await self._claim(row["session_uuid"], row["id"])):
                        return OUTCOME_HELD
                    target = fresh
                    continue
                return await self._refused(row, refusal)
            except (OSError, RuntimeError, ValueError) as exc:
                log.warning("session_chat_delivery_failed", session_id=target.session_id, error_type=type(exc).__name__)
                await self._stop(row, STOP_UNKNOWN, REASON_DELIVERY_FAILED)
                return "uncertain"
            ids = [receipt.uuid] if isinstance(receipt, port.RecordReceipt) else []
            after_send = await self.post_mark(row["session_uuid"], mark.conv)
            won = await asyncio.to_thread(self.store.set_status, [row["id"]], states.SUBMITTED, reason=None, only_from=(states.SENDING,))
            if won:
                await asyncio.to_thread(self.store.update, row["id"], ids=json.dumps(ids), post_mark=after_send)
            return None

    async def _refused(self, row: Row, refusal: port.DeliveryRefused) -> str:
        if refusal.code == CODE_RETURNED_TO_BOX:
            await asyncio.to_thread(self.store.update, row["id"], state=states.RETURNED_TO_BOX, reason=refusal.code)
            self._notify(row["session_uuid"])
            return "returned_to_box"
        if refusal.code == CODE_WAIT_OVER:
            await self._wait_over(row)
            return OUTCOME_HELD
        if refusal.code in CODES_HELD_HERE:
            await self._hold([row], refusal.code, claimed=True)
            return OUTCOME_HELD
        if refusal.code in CODES_TEXT_MAY_HAVE_LANDED:
            await self._stop(row, STOP_UNKNOWN, refusal.code)
            return "uncertain"
        if refusal.code == CODE_NOT_SUBMITTED:
            await self._stop(row, STOP_NOT_SUBMITTED, refusal.code)
            return "uncertain"
        status, reason = outbox_mod.classify_refusal(refusal)
        if port.disposition(refusal) == port.DISPOSITION_UNCERTAIN:
            await self._stop(row, STOP_BEFORE_ENTER, refusal.code)
            return "uncertain"
        if status == outbox_mod.STATUS_HELD:
            await self._hold([row], reason, claimed=True)
            return OUTCOME_HELD
        await asyncio.to_thread(self.store.update, row["id"], state=states.FAILED, reason=refusal.qualified_code)
        self._notify(row["session_uuid"])
        return "failed"

    async def _wait_over(self, row: Row) -> None:
        fresh = await asyncio.to_thread(self.store.get, row["id"])
        if fresh is not None and self._clock() >= self.waiting.expires_at(fresh):
            await self._hold([fresh], waiting_mod.HOLD_AWAITING_OK, claimed=True)
            await self.waiting.announce([fresh])
        else:
            await self._hold([row], None, claimed=True)

    async def _stop(self, row: Row, stop_kind: str, reason: str) -> None:
        await asyncio.to_thread(self.store.update, row["id"], state=states.UNCERTAIN, reason=reason, stop_kind=stop_kind)
        self._notify(row["session_uuid"])
