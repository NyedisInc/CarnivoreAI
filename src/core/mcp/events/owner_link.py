
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from src.core.approvals.bounds import CUT_HEAD, CUT_MIDDLE, fit_text

LINK_TTL_SECONDS = 900
MAX_LINKS = 200
TOMBSTONE_SECONDS = 3600

LIVE, USED, REVOKED = "live", "used", "revoked"

LINK_UNKNOWN, LINK_USED, LINK_EXPIRED, LINK_REVOKED = "link_unknown", "link_used", "link_expired", "link_revoked"


class LinkError(Exception):

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class LinkRecord:

    source: str
    item_id: str
    fingerprint: str
    principal: str
    expires_at: float
    status: str = LIVE
    ended_at: Optional[float] = None


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class LinkStore:

    def __init__(self, clock: Callable[[], float] = time.time, ttl: int = LINK_TTL_SECONDS) -> None:
        self._clock = clock
        self._ttl = ttl
        self._lock = threading.Lock()
        self._rows: Dict[str, LinkRecord] = {}

    @property
    def ttl_minutes(self) -> int:
        return max(1, self._ttl // 60)

    def _prune(self, now: float) -> None:
        for key, row in list(self._rows.items()):
            end = row.ended_at if row.ended_at is not None else row.expires_at
            if now > end + TOMBSTONE_SECONDS:
                del self._rows[key]
        while len(self._rows) >= MAX_LINKS:
            del self._rows[min(self._rows, key=lambda k: self._rows[k].expires_at)]

    def mint(self, *, source: str, item_id: str, fingerprint: str, principal: str) -> Tuple[str, float]:
        token = secrets.token_urlsafe(32)
        now = self._clock()
        with self._lock:
            self._prune(now)
            row = LinkRecord(source, item_id, fingerprint, principal, now + self._ttl)
            self._rows[_digest(token)] = row
        return token, row.expires_at

    def _row(self, token: Any, now: float) -> LinkRecord:
        row = self._rows.get(_digest(token)) if isinstance(token, str) and 0 < len(token) <= 200 else None
        if row is None:
            raise LinkError(LINK_UNKNOWN)
        if row.status == USED:
            raise LinkError(LINK_USED)
        if row.status == REVOKED:
            raise LinkError(LINK_REVOKED)
        if now >= row.expires_at:
            raise LinkError(LINK_EXPIRED)
        return row

    def peek(self, token: Any) -> LinkRecord:
        with self._lock:
            return self._row(token, self._clock())

    def consume(self, token: Any) -> LinkRecord:
        with self._lock:
            now = self._clock()
            row = self._row(token, now)
            row.status, row.ended_at = USED, now
            return row

    def revoke_items(self, item_ids: Iterable[str]) -> int:
        ids, count = set(item_ids), 0
        with self._lock:
            now = self._clock()
            for row in self._rows.values():
                if row.status == LIVE and row.item_id in ids:
                    row.status, row.ended_at = REVOKED, now
                    count += 1
        return count

    def revoke_principal(self, principal: str) -> int:
        count = 0
        with self._lock:
            now = self._clock()
            for row in self._rows.values():
                if row.status == LIVE and row.principal == principal:
                    row.status, row.ended_at = REVOKED, now
                    count += 1
        return count


_STORE: Optional[LinkStore] = None


def get_store() -> LinkStore:
    global _STORE
    if _STORE is None:
        _STORE = LinkStore()
    return _STORE


def set_store(store: Optional[LinkStore]) -> None:
    global _STORE
    _STORE = store



CHOICE_APPROVE, CHOICE_DENY, CHOICE_CANCEL, CHOICE_OTHER = "approve", "deny", "cancel", "other"
OPTION_PREFIX = "opt:"
SOURCES = ("dialog", "agent_action")


def _one_line(text: Any, limit: int = 200) -> str:
    return fit_text(" ".join(str(text or "").split()), limit)


def requester_of(item: Dict[str, Any]) -> str:
    names = ("requester", "external_client", "caller") if item.get("source") == "agent_action" else ("session_name", "caller", "session_id")
    return next((str(item[name]) for name in names if item.get(name)), "an agent")


def is_cut(body: Any) -> bool:
    text = str(body or "")
    return text.startswith(CUT_HEAD) or CUT_MIDDLE in text


def choices_for(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    source = item.get("source")
    if source not in SOURCES or item.get("host", "local") != "local" or str(item.get("session_id") or "").startswith("remote:"):
        return []

    def row(cid: str, label: str, consequence: str, recommended: bool = False, needs_text: bool = False) -> Dict[str, Any]:
        return {"id": cid, "label": _one_line(label, 120), "consequence": _one_line(consequence, 300),
                "recommended": recommended, "needs_text": needs_text}

    summary = _one_line(item.get("summary") or item.get("question"), 200)
    if source == "agent_action":
        return [row(CHOICE_APPROVE, "approve", f"runs: {summary}"),
                row(CHOICE_DENY, "deny", "nothing runs and the agent is told no")]
    out: List[Dict[str, Any]] = []
    if item.get("plain_yes"):
        out.append(row(CHOICE_APPROVE, str(item["plain_yes"]), f"the agent proceeds: {summary}"))
    if item.get("plain_no"):
        out.append(row(CHOICE_DENY, str(item["plain_no"]), "the agent is told no and carries on without it"))
    if not out:
        for index, label in enumerate(item.get("options") or []):
            out.append(row(f"{OPTION_PREFIX}{index}", str(label), f"answers the prompt with: {_one_line(label, 120)}",
                           recommended="(recommended)" in str(label).lower()))
        if item.get("has_other"):
            out.append(row(CHOICE_OTHER, "other (type an answer)", "answers the prompt with the text you type", needs_text=True))
    if out:
        out.append(row(CHOICE_CANCEL, "cancel", "closes the prompt without choosing"))
    return out
