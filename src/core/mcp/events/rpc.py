
from __future__ import annotations

import asyncio
from typing import Any, Callable, Optional

import structlog

from src.core.crosstalk import store as crosstalk_store
from src.core.mcp.caller import AgentCaller
from src.core.mcp.events.catalog import (
    FilterAuthorizationError,
    FilterValidationError,
    is_bridge_event,
    list_events_for_caller,
    principal_id_for,
    validate_and_authorize_filters,
)
from src.core.mcp.events.dispatcher import EventDispatcher, get_dispatcher, is_events_enabled
from src.core.mcp.events.signing import SigningError, decode_secret
from src.core.mcp.events.store import (
    DuplicateSubscriptionError,
    SubscriptionLimitError,
    SubscriptionRecord,
    compute_granted_ttl_ms,
    derive_subscription_id,
)
from src.core.mcp.events.transport import CallbackError, verify_callback

logger = structlog.get_logger(__name__)

METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
UNAUTHORIZED_FILTER = -32003
CALLBACK_ENDPOINT_ERROR = -32015

EVENT_METHODS = frozenset({"events/list", "events/subscribe", "events/unsubscribe"})


def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _err(msg_id: Any, code: int, message: str, data: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _already_subscribed(msg_id: Any, existing: SubscriptionRecord) -> dict[str, Any]:
    return _err(
        msg_id,
        INVALID_PARAMS,
        "this client already has a live subscription for this event; "
        "reuse it or unsubscribe it before subscribing a different callback url",
        data={
            "reason": "already_subscribed",
            "subscriptionId": existing.id,
            "refreshBefore": existing.refresh_before_iso(),
        },
    )


def _default_thread_participant_check(thread_id: str, principal_key: str) -> Optional[bool]:
    try:
        rows = crosstalk_store.thread(thread_id, principal_key, limit=1)
        if rows:
            return True
        with crosstalk_store.closing(crosstalk_store._conn()) as conn:
            exists = conn.execute(
                "SELECT 1 FROM crosstalk_messages WHERE thread = ? LIMIT 1", (thread_id,)
            ).fetchone()
        return False if exists is not None else None
    except Exception:  # noqa: BLE001
        return None


async def handle_event_rpc(
    msg_id: Any,
    method: str,
    params: dict[str, Any],
    caller: AgentCaller,
    *,
    dispatcher: Optional[EventDispatcher] = None,
    thread_participant_check: Optional[Callable[[str, str], Optional[bool]]] = None,
) -> dict[str, Any]:
    disp = dispatcher or get_dispatcher()
    if not disp._enabled_check():
        return _err(msg_id, METHOD_NOT_FOUND, f"method not found: {method}")

    principal_id = principal_id_for(caller)
    principal_name = caller.token_name or caller.tmux_name or principal_id
    if caller.scope == "read":
        return _err(msg_id, UNAUTHORIZED_FILTER, "MCP events need a write token. ask the owner for one in settings, then connect with it")
    if not disp._principal_active(principal_id):
        return _err(msg_id, UNAUTHORIZED_FILTER, "caller is no longer authorized for MCP events")

    if method == "events/list":
        list_cursor = params.get("cursor")
        if list_cursor is not None:
            return _err(msg_id, INVALID_PARAMS, "unknown events/list cursor")
        return _ok(msg_id, {"events": list_events_for_caller(caller)})

    if method == "events/subscribe":
        return await _handle_subscribe(
            msg_id,
            params,
            caller,
            principal_id,
            principal_name,
            disp,
            thread_participant_check or _default_thread_participant_check,
        )

    if method == "events/unsubscribe":
        return await _handle_unsubscribe(msg_id, params, caller, principal_id, disp)

    return _err(msg_id, METHOD_NOT_FOUND, f"method not found: {method}")


async def _handle_subscribe(
    msg_id: Any,
    params: dict[str, Any],
    caller: AgentCaller,
    principal_id: str,
    principal_name: str,
    disp: EventDispatcher,
    thread_check: Callable[[str, str], Optional[bool]],
) -> dict[str, Any]:
    name = params.get("name")
    raw_arguments = params.get("arguments")
    delivery = params.get("delivery")
    cursor = params.get("cursor")
    ttl_ms_raw = params.get("ttlMs")

    try:
        arguments = await asyncio.to_thread(
            validate_and_authorize_filters,
            caller,
            name,
            raw_arguments,
            thread_participant_check=thread_check,
        )
    except FilterAuthorizationError as exc:
        return _err(msg_id, UNAUTHORIZED_FILTER, str(exc))
    except FilterValidationError as exc:
        return _err(msg_id, INVALID_PARAMS, str(exc))

    if not isinstance(delivery, dict):
        return _err(msg_id, INVALID_PARAMS, "delivery must be an object")
    if delivery.get("mode") != "webhook":
        return _err(msg_id, INVALID_PARAMS, "only delivery.mode 'webhook' is supported")
    url = delivery.get("url")
    secret = delivery.get("secret")
    try:
        decode_secret(secret)
    except SigningError as exc:
        return _err(msg_id, INVALID_PARAMS, str(exc))

    try:
        granted_ttl_ms = compute_granted_ttl_ms(ttl_ms_raw)
    except ValueError as exc:
        return _err(msg_id, INVALID_PARAMS, str(exc))

    if cursor is not None and (not isinstance(cursor, str) or not cursor.isdigit()):
        return _err(msg_id, INVALID_PARAMS, "cursor must be a decimal sequence string or null")

    if arguments and is_bridge_event(name, principal_id):
        bridge = await asyncio.to_thread(disp.store.live_for_key, principal_id, name, {}, disp._clock())
        if bridge is not None:
            return _already_subscribed(msg_id, bridge)
        return _err(
            msg_id,
            INVALID_PARAMS,
            "agent.message is one bridge per account: subscribe it with arguments {} and "
            "correlate replies by the thread_id and session_id each event carries",
            data={"reason": "bridge_takes_no_filters"},
        )

    sub_id = derive_subscription_id(principal_id, str(url or ""), name, arguments)
    holder = await asyncio.to_thread(
        disp.store.live_for_key, principal_id, name, arguments, disp._clock()
    )
    if holder is not None and holder.id != sub_id:
        return _already_subscribed(msg_id, holder)
    try:
        await verify_callback(
            principal_id=principal_id,
            subscription_id=sub_id,
            url=str(url or ""),
            secret=str(secret),
            transport=disp._transport,
            cache=disp.verification_cache,
            timeout=disp._timeout_s,
            now=disp._clock(),
        )
    except CallbackError as exc:
        logger.warning(
            "mcp_event_callback_verification_failed",
            principal_id=principal_id,
            event_name=name,
            reason=exc.reason,
        )
        return _err(msg_id, CALLBACK_ENDPOINT_ERROR, str(exc), data={"reason": exc.reason})

    try:
        sub = await asyncio.to_thread(
            disp.store.upsert_subscription,
            principal_id=principal_id,
            principal_name=principal_name,
            event_name=name,
            arguments=arguments,
            callback_url=str(url),
            secret=str(secret),
            ttl_ms=granted_ttl_ms,
            now=disp._clock(),
        )
    except DuplicateSubscriptionError as exc:
        return _already_subscribed(msg_id, exc.existing)
    except SubscriptionLimitError as exc:
        return _err(msg_id, INVALID_PARAMS, str(exc))

    replay_events, truncated, head_cursor = await asyncio.to_thread(
        disp.store.replay_since, sub, cursor
    )
    if replay_events:
        disp.schedule_replay(sub, replay_events)
    out_cursor = cursor if replay_events else head_cursor

    logger.info(
        "mcp_event_subscribed",
        subscription_id=sub.id,
        principal_id=principal_id,
        event_name=sub.event_name,
        replayed=len(replay_events),
        truncated=truncated,
    )
    return _ok(
        msg_id,
        {
            "id": sub.id,
            "refreshBefore": sub.refresh_before_iso(),
            "cursor": out_cursor,
            "truncated": truncated,
        },
    )


async def _handle_unsubscribe(
    msg_id: Any,
    params: dict[str, Any],
    caller: AgentCaller,
    principal_id: str,
    disp: EventDispatcher,
) -> dict[str, Any]:
    sub_id_direct = params.get("id")
    if isinstance(sub_id_direct, str) and sub_id_direct.strip():
        await asyncio.to_thread(disp.store.delete_owned, sub_id_direct.strip(), principal_id)
        return _ok(msg_id, {})

    name = params.get("name")
    delivery = params.get("delivery")
    if not isinstance(delivery, dict) or delivery.get("mode") != "webhook":
        return _err(msg_id, INVALID_PARAMS, "delivery must specify mode 'webhook' and url")
    url = delivery.get("url")
    if not isinstance(url, str) or not url.strip():
        return _err(msg_id, INVALID_PARAMS, "delivery.url is required")
    try:
        arguments = validate_and_authorize_filters(caller, name, params.get("arguments"))
    except (FilterValidationError, FilterAuthorizationError) as exc:
        return _err(msg_id, INVALID_PARAMS, str(exc))

    sub_id = derive_subscription_id(principal_id, url, name, arguments)
    removed = await asyncio.to_thread(disp.store.delete_owned, sub_id, principal_id)
    logger.info(
        "mcp_event_unsubscribed",
        subscription_id=sub_id,
        principal_id=principal_id,
        removed=removed,
    )
    return _ok(msg_id, {})


__all__ = [
    "CALLBACK_ENDPOINT_ERROR",
    "EVENT_METHODS",
    "handle_event_rpc",
    "is_events_enabled",
]
