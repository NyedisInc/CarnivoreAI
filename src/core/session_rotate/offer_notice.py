
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Optional, Set

import structlog

from src.core import session_change_notice
from src.core.attention.raise_gate import resolve_raise
from src.core.notifications.sources import common
from src.core.session_rotate.offer import ROTATE_OFFER_BYTES, observation_offer, observation_size
from src.models import ToastNewMessage

logger = structlog.get_logger(__name__)

TOAST_KIND: str = "Notification"
NOTIFY_TYPE: str = "session.rotate_offer"
TITLE: str = "conversation is big"
STATE_SLOT_PREFIX: str = "session.rotate_offer:"
FIRST_BOOT_SLOT: str = "session.rotate_offer.first_boot"
SEED_WINDOW_SECONDS: float = 120.0
MEMO_MAX_AGE_SECONDS: float = 30 * 24 * 3600.0
PRUNE_INTERVAL_SECONDS: float = 24 * 3600.0
BYTES_PER_MB: int = 1000 * 1000


def body_copy(size: Optional[int]) -> str:
    megabytes = (size if size is not None else ROTATE_OFFER_BYTES) // BYTES_PER_MB
    return (f"this conversation is {megabytes} mb. open the session and pick rotate in its menu to continue in a fresh one. "
            "nothing rotates on its own.")


def make_offer_notice_raiser(
    manager: Any, app_state: Any, send: Callable[[str, str], None], state_dir: Optional[Path] = None,
    clock: Callable[[], float] = time.time,
) -> Callable[[Any, Any], None]:
    told: Set[str] = set()
    seen: Set[str] = set()
    first_boot = _first_boot(state_dir, clock())
    next_prune = [clock() + PRUNE_INTERVAL_SECONDS]

    def remember(conversation: str) -> None:
        told.add(conversation)
        common.write_state(STATE_SLOT_PREFIX + conversation, str(int(clock())), state_dir)

    def raise_notice(target: Any, observation: Any) -> None:
        conversation = observation_offer(observation)
        if conversation is None:
            return
        seen.add(conversation)
        _prune_due(next_prune, seen, state_dir, clock)
        if conversation in told:
            return
        if common.read_state(STATE_SLOT_PREFIX + conversation, state_dir) is not None:
            told.add(conversation)
            return
        if clock() < first_boot + SEED_WINDOW_SECONDS:
            remember(conversation)
            return
        try:
            outcome = _raise(manager, app_state, send, target.session_id, observation_size(observation))
        except Exception as exc:  # noqa: BLE001
            logger.warning("rotate_offer_notice_failed", session_id=target.session_id, error_type=type(exc).__name__)
            outcome = OUTCOME_RAISED
        if outcome != OUTCOME_UNREADABLE:
            remember(conversation)

    return raise_notice


def _first_boot(state_dir: Optional[Path], now: float) -> float:
    stored = common.read_state(FIRST_BOOT_SLOT, state_dir)
    try:
        return float(stored) if stored is not None else _stamp_first_boot(state_dir, now)
    except ValueError:
        return _stamp_first_boot(state_dir, now)


def _stamp_first_boot(state_dir: Optional[Path], now: float) -> float:
    common.write_state(FIRST_BOOT_SLOT, str(now), state_dir)
    return now


def _prune_due(next_prune: list, seen: Set[str], state_dir: Optional[Path], clock: Callable[[], float]) -> None:
    now = clock()
    if now < next_prune[0]:
        return
    next_prune[0] = now + PRUNE_INTERVAL_SECONDS

    def stale(key: str, value: str) -> bool:
        if key == FIRST_BOOT_SLOT:
            return False
        try:
            return now - float(value) > MEMO_MAX_AGE_SECONDS and key[len(STATE_SLOT_PREFIX):] not in seen
        except ValueError:
            return True

    removed = common.prune_state(STATE_SLOT_PREFIX, stale, state_dir)
    for conversation in seen:
        if common.read_state(STATE_SLOT_PREFIX + conversation, state_dir) is not None:
            common.write_state(STATE_SLOT_PREFIX + conversation, str(int(now)), state_dir)
    if removed:
        logger.info("rotate_offer_memos_pruned", removed=removed)


OUTCOME_RAISED, OUTCOME_MUTED, OUTCOME_UNREADABLE = "raised", "muted", "unreadable"


def _raise(manager: Any, app_state: Any, send: Callable[[str, str], None], session_id: str, size: Optional[int]) -> str:
    policy = manager.notification_policy_stamp(session_id)
    gate = resolve_raise(TOAST_KIND, policy_store_attached=getattr(manager, "_notification_policy_store", None) is not None, policy=policy,
                         notify_type="session.rotate_offer")
    if not gate.raises_toast:
        logger.info(gate.log_event or "attention_toast_suppressed", session_id=session_id, **gate.log_fields)
        return OUTCOME_UNREADABLE if policy is None else OUTCOME_MUTED
    toast = manager.record_toast(session_id=session_id, kind=TOAST_KIND, title=TITLE, body=body_copy(size),
                                 notify_type="session.rotate_offer")
    payload = ToastNewMessage(toast=toast).model_dump_json()
    send(session_id, payload)
    session_change_notice.publish(app_state, json.loads(payload))
    logger.info("rotate_offer_notified", session_id=session_id)
    return OUTCOME_RAISED


__all__ = ["NOTIFY_TYPE", "TOAST_KIND", "make_offer_notice_raiser"]
