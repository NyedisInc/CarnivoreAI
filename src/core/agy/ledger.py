
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.agy import accounts
from src.core.agy.state import cached_entries, state_folder
from src.models.provider_ledger import UsageWindow

_WINDOW_SECONDS = {"5h": 5 * 3600, "7d": 7 * 24 * 3600}
_EPOCH_PLACEHOLDER_MAX_TS = 86400.0


def _window_seconds(bucket_id: str) -> Optional[int]:
    if bucket_id.endswith("5h"):
        return _WINDOW_SECONDS["5h"]
    if bucket_id.endswith("weekly"):
        return _WINDOW_SECONDS["7d"]
    return None


def _label(bucket_id: str) -> str:
    if bucket_id.endswith("5h"):
        prefix = bucket_id[:-2].rstrip("-_")
        return "5h" if not prefix or prefix == "gemini" else f"{prefix} 5h"
    if bucket_id.endswith("weekly"):
        prefix = bucket_id[:-6].rstrip("-_")
        return "7d" if not prefix or prefix == "gemini" else f"{prefix} 7d"
    return bucket_id


def _is_inactive_placeholder(bucket_id: str, bucket: Dict[str, Any], resets: Optional[datetime], used: float) -> bool:
    if bucket_id.startswith("gemini-") or bucket.get("disabled") or used > 0.0:
        return False
    left = bucket.get("reset_in_seconds")
    if isinstance(left, (int, float)) and not isinstance(left, bool) and left > 0:
        return False
    return resets is None or resets.timestamp() <= _EPOCH_PLACEHOLDER_MAX_TS


def _resets_at(bucket: Dict[str, Any], written_at: Optional[float]) -> Optional[datetime]:
    raw = bucket.get("reset_time")
    try:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        if isinstance(raw, str) and raw:
            stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    left = bucket.get("reset_in_seconds")
    if isinstance(left, (int, float)) and not isinstance(left, bool) and written_at:
        return datetime.fromtimestamp(written_at + float(left), tz=timezone.utc)
    return None


def windows_from_state(state: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> List[UsageWindow]:
    quota = (state or {}).get("quota")
    if not isinstance(quota, dict):
        return []
    written_at = (state or {}).get("written_at")
    written_ts = float(written_at) if isinstance(written_at, (int, float)) and not isinstance(written_at, bool) else None
    written_dt = datetime.fromtimestamp(written_ts, tz=timezone.utc) if written_ts is not None else None
    now = now or datetime.now(timezone.utc)
    out: List[UsageWindow] = []
    for bucket_id, bucket in quota.items():
        if not isinstance(bucket, dict):
            continue
        fraction = bucket.get("remaining_fraction")
        if bucket.get("disabled"):
            used = 100.0
        elif isinstance(fraction, (int, float)) and not isinstance(fraction, bool):
            used = min(100.0, max(0.0, 100.0 * (1.0 - float(fraction))))
        else:
            continue
        label = _label(str(bucket_id))
        resets = _resets_at(bucket, written_ts)
        if _is_inactive_placeholder(str(bucket_id), bucket, resets, used):
            continue
        if resets is not None and resets <= now:
            if written_dt is None or resets > written_dt:
                used = 0.0
            resets = None
        out.append(UsageWindow(kind=str(bucket_id), label=label, used_pct=round(used, 2),
                               window_seconds=_window_seconds(str(bucket_id)), resets_at=resets))
    return out


def _id_of(email: str) -> Optional[str]:
    try:
        return accounts.account_id_for_email(email)
    except accounts.AgyAccountError:
        return None


def newest_state(state_dir: Path, account_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    best: Optional[Dict[str, Any]] = None
    best_key = -1.0
    for mtime, data in cached_entries(state_folder(state_dir)):
        raw_key = data.get("written_at")
        key = float(raw_key) if isinstance(raw_key, (int, float)) else mtime
        found = data.get("email")
        if not isinstance(found, str) or not found.strip():
            continue
        if account_id is not None and _id_of(found) != account_id:
            continue
        if key > best_key:
            best, best_key = data, key
    return best


def reading_for(state_dir: Path, account_id: str, copy_exists: bool) -> Dict[str, Any]:
    state = newest_state(state_dir, account_id)
    stamp = (state or {}).get("written_at")
    return {
        "credential_state": "ok" if copy_exists else "missing",
        "windows": windows_from_state(state),
        "identity": (state or {}).get("email"),
        "plan": (state or {}).get("plan_tier"),
        "fetched_at": datetime.fromtimestamp(stamp, tz=timezone.utc) if isinstance(stamp, (int, float)) else None,
    }
