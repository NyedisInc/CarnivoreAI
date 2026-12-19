
from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import structlog

from src.core.automations import models as m
from src.core.automations import pause
from src.core.automations import targets

logger = structlog.get_logger()

SPENDING_KINDS = ("agent", "recipe", "blueprint_launch", "session_message")


def spends(target: Dict[str, Any]) -> bool:
    kind = target.get("kind")
    if kind == "recipe":
        return target.get("recipe") not in m.SYSTEM_ACTIONS
    if kind == "sequence":
        return any(spends(step) for step in target.get("steps") or ())
    return kind in SPENDING_KINDS


class Verdict(NamedTuple):

    status: str
    reason: str


def _plan_spenders(target: Dict[str, Any]) -> List[Dict[str, Any]]:
    if target.get("kind") == "sequence":
        out: List[Dict[str, Any]] = []
        for step in target.get("steps") or ():
            if isinstance(step, dict):
                out.extend(_plan_spenders(step))
        return out
    return [target] if spends(target) and not target.get("api_key_connection_id") else []


def login_of(target: Dict[str, Any], account_hint: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    from src.core.byoai.contracts import ByoaiError  # noqa: PLC0415
    from src.core.byoai.native import cli_run  # noqa: PLC0415
    from src.core.swarm.cards import capacity  # noqa: PLC0415

    if target.get("kind") == "sequence":
        steps = [s for s in (target.get("steps") or ()) if isinstance(s, dict)]
        spending = [s for s in steps if spends(s)]
        target = next((s for s in reversed(spending) if s.get("login_account_id")),
                      spending[-1] if spending else (steps[-1] if steps else {}))
    chosen = target.get("login_account_id") or ""
    if chosen:
        return chosen, cli_run.profile_dir("claude", chosen)
    if account_hint:
        try:
            return account_hint, cli_run.profile_dir("claude", account_hint)
        except ByoaiError:
            pass
    return capacity.account_for(None), None


def evaluate(automation: Dict[str, Any], run: Dict[str, Any], live: List[Dict[str, Any]],
             account_hint: Optional[str] = None) -> Tuple[Optional[Verdict], Dict[str, Any]]:
    notes: Dict[str, Any] = {}
    if not automation["enabled"] and run.get("trigger") != "run_now":
        return Verdict(m.SKIPPED, m.R_DISABLED), notes
    if run.get("trigger") != "run_now" and pause.is_paused():
        return Verdict(m.SKIPPED, m.R_PAUSED), notes
    run_seq = run.get("seq") or next((r.get("seq") for r in live if r["run_id"] == run["run_id"]), None)
    others = [
        r for r in live
        if r["run_id"] != run["run_id"]
        and (
            r["status"] in (m.RUNNING, m.WAITING)
            or (r["status"] == m.CLAIMED and (run_seq is None or r.get("seq") is None or r["seq"] < run_seq))
        )
    ]
    if any(r["automation_id"] == automation["automation_id"] for r in others):
        return Verdict(m.SKIPPED, m.R_PREV_RUNNING), notes
    if len(others) >= m.MAX_LIVE_RUNS:
        return Verdict(m.SKIPPED, m.R_TWO_RUNNING), notes
    target = automation["target"]
    check = targets.VALIDATORS.get(target["kind"])
    problem = check(target) if check else None
    if problem:
        logger.info("automation_target_missing", automation_id=automation["automation_id"], problem=problem)
        return Verdict(m.FAILED, m.R_TARGET_MISSING), notes
    if not spends(target):
        return None, notes
    from src.core.byoai.contracts import ByoaiError  # noqa: PLC0415
    from src.core.byoai.native import claude_cli  # noqa: PLC0415
    from src.core.swarm.cards import capacity  # noqa: PLC0415
    from src.core.provider_ledger import refresh_guard  # noqa: PLC0415

    try:
        account_id, profile = login_of(target, account_hint)
    except ByoaiError:
        return Verdict(m.SKIPPED, m.R_LOGIN), notes
    if claude_cli._login_unusable(profile, account_id or ""):
        return Verdict(m.SKIPPED, m.R_LOGIN), notes
    plan_steps = _plan_spenders(target)
    if plan_steps:
        checked_accounts: List[Optional[str]] = []
        for step in plan_steps:
            try:
                step_account, _ = login_of(step, account_hint)
            except ByoaiError:
                return Verdict(m.SKIPPED, m.R_LOGIN), notes
            if step_account not in checked_accounts:
                checked_accounts.append(step_account)
        for step_account in checked_accounts:
            usage = capacity.usage_state(step_account)
            notes["usage"] = usage.pct if usage.pct is not None else "unknown"
            if usage.floor:
                return Verdict(m.SKIPPED, m.R_USAGE), notes
    busy = refresh_guard.busy_reason(profile)
    if busy == refresh_guard.BUSY_REFRESH_LOCK:
        return Verdict(m.SKIPPED, m.R_REFRESH), notes
    if busy == refresh_guard.BUSY_CLAUDE_RUNNING:
        notes["claude_running"] = True
    return None, notes
