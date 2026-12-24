
from __future__ import annotations

import asyncio
from collections import deque
import time
import dataclasses
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Deque, Mapping, Optional, Sequence

import structlog

from src.core.mcp import token_store
from src.core.mcp.caller import TOKEN_ID_PREFIX
from src.core.mcp.events import owner_link
from src.core.mcp.events.catalog import (
    EVENT_AGENT_MESSAGE,
    build_crosstalk_message_payload,
    build_notify_event,
    matches_subscription,
)
from src.core.mcp.events.signing import SigningError, build_signed_headers, encode_json_body
from src.core.mcp.events.store import StoredEvent, SubscriptionRecord, SubscriptionStore, get_store
from src.core.mcp.events.transport import (
    DEFAULT_TIMEOUT_S,
    CallbackError,
    TransportFn,
    VerificationCache,
    post_validated,
)

logger = structlog.get_logger(__name__)

DEFAULT_RETRY_DELAYS: tuple[float, ...] = (1.0, 4.0, 16.0)
MAX_INFLIGHT_TASKS = 64
RETRYABLE_HTTP_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
DEFAULT_LOOP_MAX_EVENTS = 20
DEFAULT_LOOP_WINDOW_S = 60.0


def is_events_enabled() -> bool:
    from src.config import settings

    try:
        cfg = settings.load_auth_config().mcp
        return bool(cfg.enabled and cfg.events_enabled)
    except (ValueError, OSError):
        return False


def default_principal_active(principal_id: str, now: Optional[float] = None) -> bool:
    if not principal_id:
        return False
    if principal_id.startswith(TOKEN_ID_PREFIX):
        token_id = principal_id[len(TOKEN_ID_PREFIX):]
        store = token_store.get_store()
        if store.refused:
            return False
        ts = time.time() if now is None else now
        for row in store.list():
            if row["id"] == token_id:
                exp = row.get("expires_at")
                return row.get("scope") == "write" and (exp is None or ts < float(exp))
        return False
    return True


@dataclass(frozen=True)
class DeliveryOutcome:

    subscription_id: str
    event_id: str
    status: str
    attempts: int
    http_status: Optional[int] = None
    reason: str = ""
    correlation_id: Optional[str] = None


class EventDispatcher:

    def __init__(
        self,
        *,
        store_getter: Callable[[], SubscriptionStore] = get_store,
        transport: Optional[TransportFn] = None,
        enabled_check: Callable[[], bool] = is_events_enabled,
        principal_active: Callable[[str], bool] = default_principal_active,
        retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        verification_cache: Optional[VerificationCache] = None,
        loop_max_events: int = DEFAULT_LOOP_MAX_EVENTS,
        loop_window_s: float = DEFAULT_LOOP_WINDOW_S,
    ) -> None:
        self._store_getter = store_getter
        self._transport = transport or post_validated
        self._enabled_check = enabled_check
        self._principal_active = principal_active
        self._retry_delays = tuple(retry_delays)
        self._timeout_s = timeout_s
        self._clock = clock
        self._sleep = sleep
        self.verification_cache = verification_cache or VerificationCache()
        self._loop_max_events = loop_max_events
        self._loop_window_s = loop_window_s
        self._sub_window: dict[str, Deque[float]] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._tasks: set[asyncio.Task] = set()

    @property
    def store(self) -> SubscriptionStore:
        return self._store_getter()

    def bind_loop(self, loop: Optional[asyncio.AbstractEventLoop]) -> None:
        self._loop = loop

    async def stop(self) -> None:
        self._loop = None
        pending_tasks = list(self._tasks)
        for task in pending_tasks:
            task.cancel()
        self._tasks.clear()
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)

    async def join(self) -> None:
        await asyncio.sleep(0)
        while self._tasks:
            batch = list(self._tasks)
            await asyncio.gather(*batch, return_exceptions=True)
            await asyncio.sleep(0)

    def revoke_principal(self, principal_id: str) -> int:
        self.verification_cache.invalidate_principal(principal_id)
        owner_link.get_store().revoke_principal(principal_id)
        removed = self.store.delete_for_principal(principal_id)
        if removed:
            logger.info("mcp_events_principal_revoked", principal_id=principal_id, removed=removed)
        return removed

    def _spawn(self, coro: Awaitable[Any]) -> None:
        if len(self._tasks) >= MAX_INFLIGHT_TASKS:
            logger.warning("mcp_events_inflight_cap_reached", inflight=len(self._tasks))
            if hasattr(coro, "close"):
                coro.close()
            return
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _schedule(self, coro: Awaitable[Any]) -> None:
        running: Optional[asyncio.AbstractEventLoop] = None
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        target = self._loop or running
        if target is None:
            if hasattr(coro, "close"):
                coro.close()
            return
        if running is target:
            self._spawn(coro)
            return
        try:
            target.call_soon_threadsafe(self._spawn, coro)
        except RuntimeError:
            if hasattr(coro, "close"):
                coro.close()
            logger.warning("mcp_events_loop_closed")

    def schedule_replay(self, sub: SubscriptionRecord, events: Sequence[StoredEvent]) -> None:
        if not events:
            return

        async def _run_replay() -> None:
            for evt in events:
                await self.deliver_one(sub.id, evt)

        self._schedule(_run_replay())

    def offer_event(
        self,
        *,
        event_name: str,
        data: Mapping[str, Any],
        target_principal: Optional[str] = None,
        event_id: Optional[str] = None,
        occurred_at: Optional[float] = None,
        correlation_id: Optional[str] = None,
        source_principal: Optional[str] = None,
        log_data: Optional[Mapping[str, Any]] = None,
    ) -> None:
        if not self._enabled_check():
            return
        try:
            stored = self.store.record_event(
                event_name=event_name,
                data=data if log_data is None else log_data,
                target_principal=target_principal,
                event_id=event_id,
                occurred_at=occurred_at,
                correlation_id=correlation_id,
                source_principal=source_principal,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp_events_record_failed", event_name=event_name, error=type(exc).__name__)
            return
        if log_data is not None:
            stored = dataclasses.replace(stored, data=dict(data))
        self._schedule(self.dispatch_stored(stored))

    def emit_crosstalk_message(self, message: Mapping[str, Any]) -> None:
        receiver_key = str(message.get("receiver_key") or "")
        if not receiver_key.startswith(TOKEN_ID_PREFIX):
            return
        msg_id = str(message.get("id") or "")
        if not msg_id:
            return
        sender_key = str(message.get("sender_key") or message.get("sender_id") or "") or None
        payload = build_crosstalk_message_payload(message)
        self.offer_event(
            event_name=EVENT_AGENT_MESSAGE,
            data=payload,
            target_principal=receiver_key,
            event_id=f"evt_ct_{msg_id}",
            occurred_at=float(message.get("created_at") or self._clock()),
            correlation_id=msg_id,
            source_principal=sender_key,
        )

    def emit_notify_event(self, event: Any) -> None:
        mapped = build_notify_event(event)
        if mapped is None:
            return
        event_name, data, target_principal = mapped
        instance_key = str(getattr(event, "instance_key", "") or "")
        event_id = f"evt_nf_{event_name}_{instance_key}" if instance_key else None
        self.offer_event(
            event_name=event_name,
            data=data,
            target_principal=target_principal,
            event_id=event_id,
            occurred_at=float(getattr(event, "ts", self._clock())),
            correlation_id=instance_key or None,
        )

    async def dispatch_stored(self, event: StoredEvent) -> list[DeliveryOutcome]:
        if not self._enabled_check():
            return []
        subs = self.store.list_active(event_name=event.event_name, now=self._clock())
        outcomes: list[DeliveryOutcome] = []
        for sub in subs:
            if not matches_subscription(
                event_name=event.event_name,
                data=event.data,
                target_principal=event.target_principal,
                sub_principal=sub.principal_id,
                sub_event_name=sub.event_name,
                sub_filters=sub.arguments,
            ):
                continue
            outcomes.append(await self.deliver_one(sub.id, event))
        return outcomes

    def _allow_within_loop_cap(self, subscription_id: str, now: float) -> bool:
        if self._loop_max_events <= 0 or self._loop_window_s <= 0:
            return True
        stamps = self._sub_window.setdefault(subscription_id, deque())
        while stamps and (now - stamps[0]) >= self._loop_window_s:
            stamps.popleft()
        if len(stamps) >= self._loop_max_events:
            return False
        stamps.append(now)
        return True

    async def deliver_one(self, subscription_id: str, event: StoredEvent) -> DeliveryOutcome:
        if self.store.is_delivered(subscription_id, event.event_id):
            return DeliveryOutcome(
                subscription_id,
                event.event_id,
                "skipped",
                0,
                reason="already_delivered",
                correlation_id=event.correlation_id,
            )

        sub_initial = self.store.get(subscription_id)
        if sub_initial is not None and event.source_principal and event.source_principal == sub_initial.principal_id:
            self.store.mark_delivery(
                subscription_id,
                event.event_id,
                "suppressed",
                0,
                correlation_id=event.correlation_id,
            )
            logger.info(
                "mcp_event_loop_suppressed",
                subscription_id=subscription_id,
                event_id=event.event_id,
                reason="self_origin_loop",
            )
            return DeliveryOutcome(
                subscription_id,
                event.event_id,
                "suppressed",
                0,
                reason="self_origin_loop",
                correlation_id=event.correlation_id,
            )

        if not self._allow_within_loop_cap(subscription_id, self._clock()):
            self.store.mark_delivery(
                subscription_id,
                event.event_id,
                "suppressed",
                0,
                correlation_id=event.correlation_id,
            )
            logger.warning(
                "mcp_event_loop_suppressed",
                subscription_id=subscription_id,
                event_id=event.event_id,
                reason="loop_rate_limit",
            )
            return DeliveryOutcome(
                subscription_id,
                event.event_id,
                "suppressed",
                0,
                reason="loop_rate_limit",
                correlation_id=event.correlation_id,
            )

        try:
            body = encode_json_body(event.wire_payload())
        except SigningError as exc:
            self.store.mark_delivery(
                subscription_id, event.event_id, "dropped", 0, correlation_id=event.correlation_id
            )
            logger.warning("mcp_event_payload_invalid", subscription_id=subscription_id, error=str(exc))
            return DeliveryOutcome(
                subscription_id,
                event.event_id,
                "failed",
                0,
                reason="payload_invalid",
                correlation_id=event.correlation_id,
            )

        max_attempts = 1 + len(self._retry_delays)
        last_status: Optional[int] = None
        last_reason = ""

        for attempt in range(1, max_attempts + 1):
            now = self._clock()
            if not self._enabled_check():
                return DeliveryOutcome(
                    subscription_id,
                    event.event_id,
                    "skipped",
                    attempt - 1,
                    reason="disabled",
                    correlation_id=event.correlation_id,
                )
            sub = self.store.get(subscription_id)
            if sub is None or now >= sub.expires_at:
                if sub is not None:
                    self.store.delete_by_id(subscription_id)
                return DeliveryOutcome(
                    subscription_id,
                    event.event_id,
                    "skipped",
                    attempt - 1,
                    reason="expired_or_removed",
                    correlation_id=event.correlation_id,
                )
            if not self._principal_active(sub.principal_id):
                self.revoke_principal(sub.principal_id)
                return DeliveryOutcome(
                    subscription_id,
                    event.event_id,
                    "revoked",
                    attempt - 1,
                    reason="principal_revoked",
                    correlation_id=event.correlation_id,
                )

            headers = build_signed_headers(
                webhook_id=event.event_id,
                subscription_id=sub.id,
                body=body,
                secret=sub.secret,
                previous_secret=sub.active_previous_secret(now),
                now=now,
            )

            retryable = False
            try:
                result = await self._transport(sub.callback_url, body, headers, self._timeout_s)
                last_status = result.status
                if 200 <= result.status < 300:
                    self.store.mark_delivery(
                        sub.id,
                        event.event_id,
                        "remote_accepted",
                        attempt,
                        seq=event.seq,
                        correlation_id=event.correlation_id,
                        http_status=result.status,
                    )
                    logger.info(
                        "mcp_event_remote_accepted",
                        subscription_id=sub.id,
                        event_name=event.event_name,
                        event_id=event.event_id,
                        correlation_id=event.correlation_id,
                        attempts=attempt,
                        status=result.status,
                    )
                    return DeliveryOutcome(
                        sub.id,
                        event.event_id,
                        "remote_accepted",
                        attempt,
                        http_status=result.status,
                        correlation_id=event.correlation_id,
                    )
                if result.status == 410:
                    self.store.delete_by_id(sub.id)
                    self.store.mark_delivery(
                        sub.id,
                        event.event_id,
                        "gone",
                        attempt,
                        correlation_id=event.correlation_id,
                        http_status=410,
                    )
                    logger.info("mcp_event_subscription_gone", subscription_id=sub.id, event_id=event.event_id)
                    return DeliveryOutcome(
                        sub.id,
                        event.event_id,
                        "gone",
                        attempt,
                        http_status=410,
                        reason="gone",
                        correlation_id=event.correlation_id,
                    )
                if result.status == 413:
                    self.store.mark_delivery(
                        sub.id,
                        event.event_id,
                        "failed",
                        attempt,
                        correlation_id=event.correlation_id,
                        http_status=413,
                    )
                    logger.warning("mcp_event_payload_too_large", subscription_id=sub.id, event_id=event.event_id)
                    return DeliveryOutcome(
                        sub.id,
                        event.event_id,
                        "failed",
                        attempt,
                        http_status=413,
                        reason="payload_too_large",
                        correlation_id=event.correlation_id,
                    )
                if 300 <= result.status < 400:
                    last_reason = "redirect_blocked"
                elif result.status in RETRYABLE_HTTP_STATUSES:
                    retryable = True
                    last_reason = f"http_{result.status}"
                else:
                    last_reason = f"http_{result.status}"
            except CallbackError as exc:
                last_reason = exc.reason
                retryable = exc.reason in ("timeout", "network_error")
            except Exception as exc:  # noqa: BLE001
                last_reason = type(exc).__name__
                retryable = False

            if not retryable or attempt >= max_attempts:
                break
            await self._sleep(self._retry_delays[attempt - 1])

        self.store.mark_delivery(
            subscription_id,
            event.event_id,
            "failed",
            max_attempts if retryable else attempt,
            correlation_id=event.correlation_id,
            http_status=last_status,
        )
        logger.warning(
            "mcp_event_delivery_failed",
            subscription_id=subscription_id,
            event_name=event.event_name,
            event_id=event.event_id,
            correlation_id=event.correlation_id,
            status=last_status,
            reason=last_reason,
        )
        return DeliveryOutcome(
            subscription_id,
            event.event_id,
            "failed",
            attempt,
            http_status=last_status,
            reason=last_reason,
            correlation_id=event.correlation_id,
        )


_dispatcher: Optional[EventDispatcher] = None


def get_dispatcher() -> EventDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = EventDispatcher()
    return _dispatcher


def set_dispatcher(dispatcher: Optional[EventDispatcher]) -> None:
    global _dispatcher
    _dispatcher = dispatcher
