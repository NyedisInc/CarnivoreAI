
from __future__ import annotations

import itertools
import json
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import structlog

from src.core import session_change_notice
from src.core.ui_preferences import optional_alerts
from src.core.attention.raise_gate import resolve_raise
from src.core.stuck import constants as C, expected
from src.core.stuck.announced_store import AnnouncedStore, default_store as default_announced_store
from src.core.stuck.model import StuckItem
from src.models import ToastNewMessage

logger = structlog.get_logger(__name__)

FORGET_AFTER_SECONDS: float = 3600.0

TOAST_KIND: str = "Notification"

TITLES: Dict[str, str] = {
    C.KIND_LEFTOVER_SHELL: "a leftover shell is still running",
    C.KIND_SLEEP_LOOP: "a sleep loop is still running",
    C.KIND_LONG_SHELL: "a shell looks stuck",
    C.KIND_PARKED_WAIT: "a parked agent has waited a long time",
    C.KIND_FROZEN_PANE: "this session looks frozen",
    C.KIND_OPEN_TOOL_CALL: "a tool call has not returned",
    C.KIND_CODEX_SILENT: "this codex turn has gone quiet",
}


def notice_copy(item: StuckItem) -> Tuple[str, str]:
    title = TITLES.get(item.kind, "something looks stuck")
    body = (item.detail + ". " if item.detail else "") + "nothing was stopped. open the session to review it."
    return title, body


def make_stuck_notice_raiser(
    manager: Any, app_state: Any, send: Callable[[str, str], None], *, clock: Callable[[], float] = time.monotonic,
    is_expected: Optional[Callable[[str, StuckItem], bool]] = None, alerts_on: Optional[Callable[[], bool]] = None,
    announced: Optional[AnnouncedStore] = None, uuid_of: Optional[Callable[[str], Optional[str]]] = None,
) -> Callable[[Any, Any], None]:
    alerts = alerts_on or (lambda: optional_alerts.enabled(app_state))
    kept = announced or default_announced_store()
    uuid_for = uuid_of or (lambda session_id: expected.session_uuid_of(manager, session_id))
    marked = is_expected or (lambda session_id, item: expected.is_expected(manager, session_id, item.key))
    told: Dict[str, Dict[str, str]] = {}
    seen_at: Dict[str, float] = {}
    uuids: Dict[str, str] = {}
    swept: set = set()
    born_at: Dict[str, float] = {}

    def forget_gone(at: float) -> None:
        for gone in [s for s, t in seen_at.items() if at - t > FORGET_AFTER_SECONDS]:
            seen_at.pop(gone, None)
            born_at.pop(gone, None)
            uuids.pop(gone, None)
            swept.discard(gone)
            told.pop(gone, None)

    def raise_notice(target: Any, observation: Any) -> None:
        session_id = target.session_id
        items = getattr(getattr(observation, "evidence", None), "stuck", None)
        if items is None:
            return
        at = clock()
        forget_gone(at)
        first = session_id not in seen_at
        seen_at[session_id] = at
        born = born_at.setdefault(session_id, at)
        present = {i.ident: i for i in items if i.kind != C.KIND_STALLED_AGENT}
        before = told.get(session_id, {})
        fresh = [] if first else _new_items(present, before)
        sweep = at - born >= C.ANNOUNCED_STARTUP_GRACE_SECONDS and session_id not in swept
        uuid = uuids.get(session_id) or (uuid_for(session_id) if present or before or sweep else None)
        if sweep:
            swept.add(session_id)
        if uuid:
            uuids[session_id] = uuid
        persisted = kept.keys_for(uuid) if uuid else None
        if persisted:
            fresh = [i for i in fresh if i.key not in persisted]
        deliver = alerts()
        to_toast, dropped = _cap([i for i in fresh if not marked(session_id, i)]) if deliver else ([], [])
        cut = {i.ident for i in dropped} | {i.ident for i in present.values() if i.key in {d.key for d in dropped}}
        stands = {ident: item.key for ident, item in present.items() if ident not in cut}
        if stands:
            told[session_id] = stands
        else:
            told.pop(session_id, None)
        if uuid and persisted is not None:
            ended = set(before.values())
            if at - born >= C.ANNOUNCED_STARTUP_GRACE_SECONDS:
                ended |= persisted
            _keep_announced(kept, uuid, stands=set(stands.values()), ended=ended - {i.key for i in present.values()}, at=datetime.now(timezone.utc))
        for item in to_toast:
            try:
                _raise(manager, app_state, send, session_id, item)
            except Exception as exc:  # noqa: BLE001
                logger.warning("stuck_notice_failed", session_id=session_id, kind=item.kind, error_type=type(exc).__name__)

    return raise_notice


def _keep_announced(store: AnnouncedStore, uuid: str, *, stands: set, ended: set, at: datetime) -> None:
    store.remember(uuid, stands, at)
    store.forget(uuid, ended)


def _cap(items: List[StuckItem]) -> Tuple[List[StuckItem], List[StuckItem]]:
    firsts: Dict[str, int] = {}
    for index, item in enumerate(items):
        firsts.setdefault(item.kind, index)
    rest = (index for index in range(len(items)) if index not in firsts.values())
    chosen = set(sorted(firsts.values())[:C.MAX_ITEMS])
    chosen.update(itertools.islice(rest, max(0, C.MAX_ITEMS - len(chosen))))
    return [i for n, i in enumerate(items) if n in chosen], [i for n, i in enumerate(items) if n not in chosen]


def _new_items(present: Dict[str, StuckItem], before: Dict[str, str]) -> List[StuckItem]:
    told_keys = set(before.values())
    fresh: List[StuckItem] = []
    for ident, item in present.items():
        if ident in before or item.key in told_keys:
            continue
        told_keys.add(item.key)
        fresh.append(item)
    return fresh


def _raise(manager: Any, app_state: Any, send: Callable[[str, str], None], session_id: str, item: StuckItem) -> Optional[str]:
    gate = resolve_raise(
        TOAST_KIND,
        policy_store_attached=getattr(manager, "_notification_policy_store", None) is not None,
        policy=manager.notification_policy_stamp(session_id), notify_type="session.attention")
    if not gate.raises_toast:
        logger.info(gate.log_event or "attention_toast_suppressed", session_id=session_id, **gate.log_fields)
        return None
    title, body = notice_copy(item)
    toast = manager.record_toast(session_id=session_id, kind=TOAST_KIND, title=title, body=body,
                                 notify_type="session.attention")
    payload = ToastNewMessage(toast=toast).model_dump_json()
    send(session_id, payload)
    session_change_notice.publish(app_state, json.loads(payload))
    logger.info("stuck_notified", session_id=session_id, kind=item.kind)
    return toast.id


__all__ = ["TITLES", "TOAST_KIND", "make_stuck_notice_raiser", "notice_copy"]
