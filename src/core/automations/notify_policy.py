from __future__ import annotations

from typing import Any, Dict, List, Optional

import structlog

from src.core.app_alerts import constants as alert_const
from src.core.app_alerts import service as alert_service
from src.core.automations import delivered
from src.core.automations import models as m
from src.core.automations import waiting

logger = structlog.get_logger()

REPORT_TYPE, FAILED_TYPE = "automation_report", "automation_failed"
ALERTED_KIND = "alerted"

DEFAULT_FAILURE = "failure"
DEFAULT_REPORT = "report"
DEFAULT_ALWAYS = "always"

_SEVERITY = {FAILED_TYPE: alert_const.SEV_WARN, REPORT_TYPE: alert_const.SEV_INFO}


def default_for_recipe(automation: Dict[str, Any]) -> str:
    return DEFAULT_FAILURE if automation["target"].get("recipe") in m.SYSTEM_ACTIONS else DEFAULT_REPORT


def decide(automation: Dict[str, Any], failed: bool, default_when: str = DEFAULT_FAILURE) -> Optional[str]:
    delivery = automation["delivery"]
    if not delivery.get("notify", True):
        return None
    when = delivery.get("notify_on") or default_when
    if failed:
        return FAILED_TYPE if when in (DEFAULT_ALWAYS, DEFAULT_FAILURE) else None
    return REPORT_TYPE if when in (DEFAULT_REPORT, DEFAULT_ALWAYS) else None


def tell(type_id: str, automation: Dict[str, Any], run_id: str, store: Any = None) -> None:
    kind = "failed" if type_id == FAILED_TYPE else "report"
    key = f"automation.{kind}.{run_id}"
    row = alert_service.raise_alert(
        key, source="automations", severity=_SEVERITY[type_id], title_key=f"app_alert.automation.{kind}.title",
        params={"automation": str(automation.get("name") or "")}, auto_resolve=False,
        actions=[{"id": "open", "label_key": "app_alert.automation.open", "href": f"#automations/run/{run_id}"}])
    if row is not None and store is not None:
        try:
            store.update_run(run_id, delivered=delivered.record(kind, key))
        except m.AutomationNotFound:
            pass


def decide_alerted(automation: Dict[str, Any]) -> bool:
    return bool((automation.get("delivery") or {}).get("notify", True))


def tell_alerted(automation: Dict[str, Any], run_id: str, code: int, detail: str = "", store: Any = None) -> bool:
    if not decide_alerted(automation):
        return False
    key = f"automation.failed.{run_id}"
    row = alert_service.raise_alert(
        key, source="automations", severity=alert_const.SEV_WARN, title_key="app_alert.automation.alerted.title",
        params={"automation": str(automation.get("name") or ""), "code": str(code), "detail": detail or "no output"}, auto_resolve=False,
        actions=[{"id": "open", "label_key": "app_alert.automation.open", "href": f"#automations/run/{run_id}"}])
    if row is not None and store is not None:
        try:
            store.update_run(run_id, delivered=delivered.record("report", key))
        except m.AutomationNotFound:
            pass
    return row is not None


def _missed_in_a_row(run_id: str, store: Any) -> int:
    if store is None:
        return 1
    try:
        return max(1, int(store.run(run_id).get("skip_count") or 1))
    except m.AutomationNotFound:
        return 1


def _not_run_title(missed: int, named: bool) -> str:
    if missed > 1:
        return "app_alert.automation.not_run.repeated.title" if named else "app_alert.automation.not_run.repeated.unnamed.title"
    return "app_alert.automation.not_run.title" if named else "app_alert.automation.not_run.unnamed.title"


def tell_not_run(automation: Dict[str, Any], run_id: str, slot: float, running: List[str], store: Any = None) -> bool:
    if decide(automation, True) is None:
        return False
    key = f"automation.failed.{run_id}.{int(slot)}"
    missed = _missed_in_a_row(run_id, store)
    row = alert_service.raise_alert(
        key, source="automations", severity=alert_const.SEV_WARN,
        title_key=_not_run_title(missed, bool(running)),
        params={"automation": str(automation.get("name") or ""), "due": waiting.due_text(slot), "running": ", ".join(running),
                "count": str(missed)},
        auto_resolve=False,
        actions=[{"id": "open", "label_key": "app_alert.automation.open", "href": f"#automations/run/{run_id}"}])
    if row is not None and store is not None:
        try:
            store.update_run(run_id, delivered=delivered.record("failed", key))
        except m.AutomationNotFound:
            pass
    return row is not None
