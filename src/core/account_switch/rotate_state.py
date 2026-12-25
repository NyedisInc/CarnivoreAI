
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from src.core.json_artifact import atomic_write_json, read_json_object

FILENAME = "limit_rotation.json"

MAX_ATTEMPTS = 2

COOLDOWN_SECONDS = 30 * 60

OWED_SECONDS = 10 * 60

RETENTION_SECONDS = 9 * 24 * 3600

CAPS_KEY = "_caps"
BASELINE_KEY = "_baseline"


def _parse_cap(raw: Any) -> Optional[Tuple[float, Optional[float], Optional[str]]]:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return (float(raw), None, None)
    if isinstance(raw, dict):
        until = raw.get("until")
        if not isinstance(until, (int, float)) or isinstance(until, bool):
            return None
        noted_raw = raw.get("noted_at")
        noted_at = float(noted_raw) if isinstance(noted_raw, (int, float)) and not isinstance(noted_raw, bool) else None
        kind_raw = raw.get("kind")
        kind = kind_raw if isinstance(kind_raw, str) and kind_raw else None
        return (float(until), noted_at, kind)
    return None


def default_path() -> Path:
    from src.config import settings

    return Path(settings.get_state_dir()) / FILENAME


class RotationState:

    def __init__(self, path: Optional[Path] = None, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._entries: Optional[Dict[str, Dict[str, Any]]] = None

    def _all(self) -> Dict[str, Dict[str, Any]]:
        if self._entries is None:
            raw = read_json_object(self._path or default_path(), log_event="limit_rotation_state_unreadable")
            self._entries = {k: v for k, v in (raw or {}).items() if isinstance(v, dict)}
        return self._entries

    def _save(self) -> None:
        entries = self._all()
        horizon = self._clock() - RETENTION_SECONDS
        for key in [k for k, v in entries.items() if not k.startswith("_") and float(v.get("at", 0)) < horizon]:
            del entries[key]
        caps = entries.get(CAPS_KEY)
        if isinstance(caps, dict):
            now = self._clock()
            for account in list(caps):
                parsed = _parse_cap(caps[account])
                if parsed is None or parsed[0] <= now:
                    del caps[account]
        atomic_write_json(self._path or default_path(), entries, log_event="limit_rotation_state_write_failed")

    def _entry(self, record_id: str) -> Dict[str, Any]:
        return self._all().setdefault(record_id, {"at": self._clock()})

    def may_restart(self, record_id: str) -> tuple[bool, Optional[str]]:
        entry = self._all().get(record_id, {})
        if int(entry.get("attempts", 0)) >= MAX_ATTEMPTS:
            return False, "attempts_exhausted"
        if self._clock() - float(entry.get("last_attempt", 0)) < COOLDOWN_SECONDS:
            return False, "cooldown"
        return True, None

    def record_attempt(self, record_id: str) -> None:
        entry = self._entry(record_id)
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        entry["last_attempt"] = self._clock()
        self._save()

    def continue_sent(self, record_id: str) -> bool:
        return bool(self._all().get(record_id, {}).get("continue_sent"))

    def mark_continue_sent(self, record_id: str) -> None:
        entry = self._entry(record_id)
        entry["continue_sent"] = True
        entry.pop("owed", None)
        self._save()

    def owe_continue(self, record_id: str, pane: Dict[str, Any]) -> None:
        entry = self._entry(record_id)
        if entry.get("continue_sent") or "owed" in entry:
            return
        entry["owed"] = {**pane, "since": self._clock()}
        self._save()

    def owed(self, record_id: str) -> Optional[Dict[str, Any]]:
        return self._all().get(record_id, {}).get("owed")

    def owed_records(self) -> Dict[str, Dict[str, Any]]:
        return {k: v["owed"] for k, v in self._all().items() if not k.startswith("_") and isinstance(v.get("owed"), dict)}

    def bind_owed_pid(self, record_id: str, pid: int) -> None:
        owed = self.owed(record_id)
        if owed is not None and owed.get("pid") is None:
            owed["pid"] = pid
            self._save()

    def owed_expired(self, record_id: str) -> bool:
        owed = self.owed(record_id)
        return owed is not None and self._clock() - float(owed.get("since", 0)) > OWED_SECONDS

    def drop_owed(self, record_id: str) -> None:
        entry = self._all().get(record_id)
        if entry is not None and entry.pop("owed", None) is not None:
            self._save()

    def claim_notice(self, record_id: str, outcome: str) -> bool:
        entry = self._entry(record_id)
        told = entry.setdefault("notified", [])
        if outcome in told:
            return False
        told.append(outcome)
        self._save()
        return True

    def note_cap(
        self,
        account_id: str,
        resets_at_epoch: float,
        *,
        kind: Optional[str] = None,
        observed_at: Optional[float] = None,
    ) -> None:
        now = self._clock()
        if resets_at_epoch <= now:
            return
        caps = self._all().setdefault(CAPS_KEY, {})
        existing = _parse_cap(caps.get(account_id))
        if existing is not None and existing[0] >= resets_at_epoch:
            return
        entry: Dict[str, Any] = {
            "until": float(resets_at_epoch),
            "noted_at": float(observed_at) if observed_at is not None else now,
        }
        if kind:
            entry["kind"] = kind
        caps[account_id] = entry
        self._save()

    def capped_accounts(self) -> set[str]:
        now = self._clock()
        caps = self._all().get(CAPS_KEY, {})
        if not isinstance(caps, dict):
            return set()
        active: set[str] = set()
        for account, raw in caps.items():
            parsed = _parse_cap(raw)
            if parsed is not None and parsed[0] > now:
                active.add(account)
        return active

    def cap_info(self, account_id: str) -> Optional[Tuple[float, Optional[float], Optional[str]]]:
        caps = self._all().get(CAPS_KEY, {})
        if not isinstance(caps, dict):
            return None
        parsed = _parse_cap(caps.get(account_id))
        if parsed is None or parsed[0] <= self._clock():
            return None
        return parsed

    def cap_until(self, account_id: str) -> Optional[float]:
        info = self.cap_info(account_id)
        return info[0] if info is not None else None

    def clear_cap(self, account_id: str) -> bool:
        caps = self._all().get(CAPS_KEY)
        if not isinstance(caps, dict) or account_id not in caps:
            return False
        del caps[account_id]
        self._save()
        return True

    def baselined(self) -> bool:
        return bool(self._all().get(BASELINE_KEY, {}).get("done"))

    def take_baseline(self, records: Dict[str, Optional[float]]) -> None:
        now = self._clock()
        self._all()[BASELINE_KEY] = {
            "at": now, "done": True, "records": sorted(r for r, until in records.items() if until is not None and until <= now),
        }
        self._save()

    def pre_existing(self, record_id: str) -> bool:
        return record_id in self._all().get(BASELINE_KEY, {}).get("records", [])
