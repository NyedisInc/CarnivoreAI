
from __future__ import annotations

import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from urllib.parse import quote
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import structlog

from src.core.app_alerts import constants as alert_constants
from src.core.app_alerts import service
from src.core.notifications.sources.login import NEEDS_LOGIN, state_word

logger = structlog.get_logger(__name__)

ALERT_SOURCE = "provider_ledger"
KEY_PREFIX = "login.expiring."
STAGE_SOON = "soon"
STAGE_URGENT = "urgent"
SOON_THRESHOLD = timedelta(hours=72)
URGENT_THRESHOLD = timedelta(hours=24)
_SECONDS_PER_DAY = 86400.0
TWO_DAYS = timedelta(hours=48)
_UNTRUSTED_STATES = frozenset({"unknown", "missing"})
_TITLE_KEY = {STAGE_SOON: "app_alert.login_expiring.soon.title", STAGE_URGENT: "app_alert.login_expiring.urgent.title"}
_TITLE_KEY_TOMORROW = "app_alert.login_expiring.tomorrow.title"
_DETAIL_KEY = {STAGE_SOON: "app_alert.login_expiring.soon.detail", STAGE_URGENT: "app_alert.login_expiring.urgent.detail"}
_SEVERITY = {STAGE_SOON: alert_constants.SEV_WARN, STAGE_URGENT: alert_constants.SEV_ERROR}
_SIGN_IN_LABEL_KEY = "app_alert.action.sign_in"


class Verdict(Enum):

    WINDOW = "window"
    CLEAR = "clear"
    KEEP = "keep"


@dataclass(frozen=True)
class Wording:

    stage: str
    days: int
    date: str
    name: str = ""


def key_for(stage: str, account_id: str) -> str:
    return f"{KEY_PREFIX}{stage}.{account_id}"


def classify(row: Any, now: datetime) -> Tuple[Verdict, Optional[Wording]]:
    deadline = getattr(row, "login_expires_at", None)
    if row.provider != "claude" or getattr(row, "relayed", False) or not isinstance(deadline, datetime):
        return Verdict.KEEP, None
    if row.credential_state in _UNTRUSTED_STATES:
        return Verdict.KEEP, None
    if state_word(row, now) == NEEDS_LOGIN:
        return Verdict.CLEAR, None
    remaining = deadline - now
    if remaining > SOON_THRESHOLD:
        return Verdict.CLEAR, None
    stage = STAGE_URGENT if remaining <= URGENT_THRESHOLD else STAGE_SOON
    days = 1 if remaining < TWO_DAYS else round(remaining.total_seconds() / _SECONDS_PER_DAY)
    return Verdict.WINDOW, Wording(stage, days, deadline.astimezone().strftime("%b %d").lower(), str(getattr(row, "name", "")))


def _title_key(wording: Wording) -> str:
    return _TITLE_KEY_TOMORROW if wording.stage == STAGE_SOON and wording.days == 1 else _TITLE_KEY[wording.stage]


def _raise(row: Any, wording: Wording) -> bool:
    href = f"#ledger/{quote(row.id, safe='')}"
    stored = service.raise_alert(
        key_for(wording.stage, row.id), source=ALERT_SOURCE, severity=_SEVERITY[wording.stage],
        title_key=_title_key(wording), detail_key=_DETAIL_KEY[wording.stage],
        params={"name": row.name, "days": wording.days, "date": wording.date},
        actions=[{"id": "sign_in", "label_key": _SIGN_IN_LABEL_KEY, "href": href}],
    )
    return stored is not None


def _resolve_all(account_id: str) -> bool:
    return all([service.resolve_checked(key_for(stage, account_id)).ok for stage in (STAGE_SOON, STAGE_URGENT)])


def _sweep_stale(wanted: Set[str], kept_ids: Set[str], known: Dict[str, Optional[Wording]]) -> bool:
    ok = True
    for account_id, wording in known.items():
        if account_id in kept_ids:
            continue
        for stage in (STAGE_SOON, STAGE_URGENT):
            if wording is None or stage != wording.stage:
                ok = service.resolve_checked(key_for(stage, account_id)).ok and ok

    def stale(rest: str) -> bool:
        return KEY_PREFIX + rest not in wanted and rest.partition(".")[2] not in kept_ids

    return service.resolve_prefix_checked(KEY_PREFIX, only=stale).ok and ok


class LoginExpiryAlerts:

    def __init__(self, *, executor: Optional[Executor] = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._executor = executor
        self._clock = clock
        self._shown: Dict[str, Wording] = {}
        self._swept = False
        self._cleared: Set[str] = set()
        self._gone: Set[str] = set()
        self._present: Set[str] = set()
        self._ticket = 0
        self._clear_ticket: Dict[str, int] = {}
        self._shown_ticket: Dict[str, int] = {}
        self._lock = threading.Lock()

    def observe(self, rows: Iterable[Any]) -> None:
        try:
            jobs = self._plan(list(rows), self._clock())
            if jobs:
                self._submit(jobs)
        except (RuntimeError, AttributeError, TypeError, ValueError) as exc:
            logger.warning("login_expiry_alert_observe_failed", error_type=type(exc).__name__, error=str(exc))

    def _plan(self, rows: List[Any], now: datetime) -> List[Callable[[], None]]:
        verdicts: Dict[str, Tuple[Any, Verdict, Optional[Wording]]] = {}
        for row in rows:
            account_id = getattr(row, "id", None)
            if account_id is None:
                continue
            try:
                verdicts[account_id] = (row, *classify(row, now))
            except (AttributeError, TypeError, ValueError) as exc:
                logger.warning("login_expiry_alert_row_failed", account_id=account_id, error_type=type(exc).__name__)
                verdicts[account_id] = (row, Verdict.KEEP, None)
        jobs: List[Callable[[], None]] = []
        with self._lock:
            if not self._swept:
                jobs.append(self._sweep_job(verdicts))
            self._cleared.intersection_update(verdicts)
            self._present = set(verdicts)
            gone = (set(self._shown) | self._gone) - set(verdicts)
            self._gone = set()
            for account_id in sorted(gone):
                self._shown.pop(account_id, None)
                self._shown_ticket.pop(account_id, None)
                self._clear_ticket.pop(account_id, None)
                jobs.append(self._removal_job(account_id))
            for account_id, (row, verdict, wording) in verdicts.items():
                jobs.extend(self._job_for(account_id, row, verdict, wording))
        return jobs

    def _sweep_job(self, verdicts: Dict[str, Tuple[Any, Verdict, Optional[Wording]]]) -> Callable[[], None]:
        self._swept = True
        wanted = {key_for(w.stage, i) for i, (_r, v, w) in verdicts.items() if v is Verdict.WINDOW and w}
        kept = {i for i, (_r, v, _w) in verdicts.items() if v is Verdict.KEEP}
        known = {i: w for i, (_r, _v, w) in verdicts.items()}
        self._cleared.update(i for i, (_r, v, _w) in verdicts.items() if v is Verdict.CLEAR)

        def sweep() -> None:
            if not _sweep_stale(wanted, kept, known):
                with self._lock:
                    self._swept = False

        return sweep

    def _removal_job(self, account_id: str) -> Callable[[], None]:

        def remove() -> None:
            if not _resolve_all(account_id):
                with self._lock:
                    if account_id not in self._present:
                        self._gone.add(account_id)

        return remove

    def _clear_job(self, account_id: str) -> Callable[[], None]:
        self._ticket += 1
        ticket = self._clear_ticket[account_id] = self._ticket

        def clear() -> None:
            if not _resolve_all(account_id):
                with self._lock:
                    if self._clear_ticket.get(account_id) == ticket:
                        self._cleared.discard(account_id)

        return clear

    def _job_for(self, account_id: str, row: Any, verdict: Verdict, wording: Optional[Wording]) -> List[Callable[[], None]]:
        before = self._shown.get(account_id)
        if verdict is Verdict.CLEAR:
            self._shown.pop(account_id, None)
            self._shown_ticket.pop(account_id, None)
            if account_id in self._cleared:
                return []
            self._cleared.add(account_id)
            return [self._clear_job(account_id)]
        if verdict is Verdict.WINDOW:
            self._cleared.discard(account_id)
        if verdict is not Verdict.WINDOW or wording is None or wording == before:
            return []
        self._shown[account_id] = wording
        self._ticket += 1
        ticket = self._shown_ticket[account_id] = self._ticket
        other = None if before is not None and before.stage == wording.stage else (
            STAGE_SOON if wording.stage == STAGE_URGENT else STAGE_URGENT)

        def apply() -> None:
            if not _raise(row, wording) or (other is not None and not service.resolve_checked(key_for(other, account_id)).ok):
                with self._lock:
                    if self._shown_ticket.get(account_id) == ticket:
                        self._shown.pop(account_id, None)
                        del self._shown_ticket[account_id]

        return [apply]

    def _submit(self, jobs: List[Callable[[], None]]) -> None:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="login-expiry-alert")
        for job in jobs:
            self._executor.submit(job)
