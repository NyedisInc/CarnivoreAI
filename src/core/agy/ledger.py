
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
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


ACCOUNT_SNAPSHOT_FOLDER = "accounts"

_SNAPSHOT_FIELDS = ("email", "plan_tier", "quota", "written_at")


def _account_snapshot_path(state_dir: Path, account_id: str) -> Path:
    return state_folder(state_dir) / ACCOUNT_SNAPSHOT_FOLDER / f"{account_id}.json"


def save_account_snapshot(state_dir: Path, account_id: str, state: Dict[str, Any]) -> None:
    if not account_id or not isinstance(state, dict):
        return
    snap = {k: state[k] for k in _SNAPSHOT_FIELDS if k in state}
    if not snap.get("email") and not snap.get("quota"):
        return
    path = _account_snapshot_path(state_dir, account_id)
    new_ts = snap.get("written_at")
    new_key = float(new_ts) if isinstance(new_ts, (int, float)) and not isinstance(new_ts, bool) else 0.0
    try:
        if path.is_file():
            existing = json.loads(path.read_text(encoding="utf-8"))
            old_ts = existing.get("written_at") if isinstance(existing, dict) else None
            old_key = float(old_ts) if isinstance(old_ts, (int, float)) and not isinstance(old_ts, bool) else 0.0
            if new_key and old_key >= new_key:
                return
            if not new_key and existing == snap:
                return
    except (OSError, ValueError):
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(snap, handle, sort_keys=True)
        os.replace(tmp, path)
    except OSError:
        pass


def load_account_snapshot(state_dir: Path, account_id: str) -> Optional[Dict[str, Any]]:
    if not account_id:
        return None
    try:
        data = json.loads(_account_snapshot_path(state_dir, account_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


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
    if account_id is not None:
        if best is not None:
            save_account_snapshot(state_dir, account_id, best)
        else:
            return load_account_snapshot(state_dir, account_id)
    return best


def reading_for(state_dir: Path, account_id: str, copy_exists: Optional[bool]) -> Dict[str, Any]:
    state = newest_state(state_dir, account_id)
    stamp = (state or {}).get("written_at")
    return {
        "credential_state": "error" if copy_exists is None else "ok" if copy_exists else "missing",
        "windows": windows_from_state(state),
        "identity": (state or {}).get("email"),
        "plan": (state or {}).get("plan_tier"),
        "fetched_at": datetime.fromtimestamp(stamp, tz=timezone.utc) if isinstance(stamp, (int, float)) else None,
    }
