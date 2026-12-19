
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import structlog

from src.core.automations import models as m
from src.core.automations import schedule
from src.core.timers.cron import parse_cron

logger = structlog.get_logger()

WAIT_LIMIT_S: float = 3600.0
MIN_WAIT_FOR_ALERT_S: float = 300.0
ALERT_MIN_SLOT_GAP_S: float = 23 * 3600.0
WAITING_TRIGGERS = ("schedule", "catch_up")


def is_waiting(run: Dict[str, Any]) -> bool:
    return run.get("status") == m.CLAIMED and run.get("reason") == m.R_TWO_RUNNING


def may_wait(run: Dict[str, Any]) -> bool:
    return run.get("trigger") in WAITING_TRIGGERS and run.get("slot_at") is not None


def began(run: Dict[str, Any]) -> float:
    if run.get("trigger") == "catch_up":
        return float(run.get("created_at") or run["slot_at"])
    return float(run["slot_at"])


def deadline(run: Dict[str, Any], automation: Dict[str, Any]) -> float:
    start = began(run)
    limit = start + WAIT_LIMIT_S
    try:
        following = schedule.next_epoch(parse_cron(automation["trigger"]["cron"]), start)
    except ValueError as exc:
        logger.warning("automation_wait_cron_unusable", automation_id=automation.get("automation_id"), error=str(exc)[:100])
        return limit
    return limit if following is None else min(limit, following)


def alert_worthy(run: Dict[str, Any], automation: Dict[str, Any]) -> bool:
    return deadline(run, automation) - began(run) >= MIN_WAIT_FOR_ALERT_S


def should_alert(store: Any, run: Dict[str, Any]) -> bool:
    for older in store.runs(run["automation_id"], limit=m.RUNS_KEPT):
        if older["run_id"] == run["run_id"]:
            continue
        delivered = older.get("delivered") or {}
        key = str(delivered.get("alert_key") or "")
        if older["status"] == m.SKIPPED and older["reason"] == m.R_TWO_RUNNING and key.rsplit(".", 1)[-1].isdigit():
            return float(run["slot_at"]) - float(key.rsplit(".", 1)[-1]) >= ALERT_MIN_SLOT_GAP_S
    return True


def next_deadline(store: Any) -> Optional[float]:
    due: List[float] = []
    for run in store.waiting_runs():
        try:
            due.append(deadline(run, store.get(run["automation_id"])))
        except m.AutomationNotFound:
            continue
    return min(due) if due else None


def due_text(slot: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(slot))
