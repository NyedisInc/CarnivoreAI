
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

STATE_FOLDER = "agy-state"
CLOSED = "closed"
PROVEN = "proven"

_CODES = {"working": "busy", "tool_use": "busy", "reviewing": "busy", "idle": "idle"}


def state_folder(state_dir: Path) -> Path:
    return Path(state_dir) / STATE_FOLDER


def read_state(state_dir: Path, pid: Optional[int]) -> Optional[Dict[str, Any]]:
    if pid is None:
        return None
    try:
        with open(state_folder(state_dir) / ("%d.json" % int(pid)), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def status_code(state: Optional[Dict[str, Any]]) -> Optional[str]:
    if not state:
        return None
    if state.get("tool_confirmation_pending"):
        return "waiting"
    code = _CODES.get(str(state.get("agent_state") or ""))
    if code == "idle" and _background_running(state):
        return "busy"
    return code


def _background_running(state: Dict[str, Any]) -> bool:
    tasks = state.get("task_count")
    if isinstance(tasks, int) and not isinstance(tasks, bool) and tasks > 0:
        return True
    subagents = state.get("subagents")
    return isinstance(subagents, list) and any(
        isinstance(s, dict) and s.get("status") == "running" for s in subagents
    )


TEAMWORK_PREFIX = "teamwork"


def teamwork_active(state: Optional[Dict[str, Any]]) -> Optional[bool]:
    if not state:
        return None
    subagents = state.get("subagents")
    return isinstance(subagents, list) and any(
        isinstance(s, dict) and str(s.get("name") or "").startswith(TEAMWORK_PREFIX) and s.get("status") == "running"
        for s in subagents
    )


def _bucket_exhausted(bucket: Dict[str, Any]) -> bool:
    return bool(
        bucket.get("disabled")
        or bucket.get("remaining_fraction") == 0
        or bucket.get("remaining_amount") == 0
    )


def _is_inactive_non_gemini_placeholder(bucket_id: str, bucket: Dict[str, Any]) -> bool:
    if bucket_id.startswith("gemini-"):
        return False
    left = bucket.get("reset_in_seconds")
    if isinstance(left, (int, float)) and not isinstance(left, bool) and left > 0:
        return False
    raw_reset = bucket.get("reset_time")
    if raw_reset not in (None, "", 0, "1970-01-01T00:00:00Z"):
        return False
    return bucket.get("remaining_fraction") is None and bucket.get("remaining_amount") is None


def quota_exhausted(state: Optional[Dict[str, Any]]) -> bool:
    quota = (state or {}).get("quota")
    if not isinstance(quota, dict):
        return False
    model = (state or {}).get("model")
    model_text = ""
    if isinstance(model, dict):
        model_text = f"{model.get('id') or ''} {model.get('display_name') or ''}".lower()
    has_gemini = any(isinstance(k, str) and k.startswith("gemini-") and isinstance(v, dict) for k, v in quota.items())
    explicit_non_gemini = bool(model_text) and "gemini" not in model_text
    for bucket_id, bucket in quota.items():
        if not isinstance(bucket, dict):
            continue
        key = str(bucket_id)
        if has_gemini and not explicit_non_gemini and not key.startswith("gemini-"):
            continue
        if _is_inactive_non_gemini_placeholder(key, bucket):
            continue
        if _bucket_exhausted(bucket):
            return True
    return False


def _close(path: Path) -> bool:
    from src.core.agy.accounts import AgyAccountError, account_id_for_email

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        kept = path.parent / CLOSED / account_id_for_email(str(state.get("email") or ""))
        kept.parent.mkdir(mode=0o700, exist_ok=True)
        os.replace(path, kept)
        os.utime(kept)
    except (OSError, ValueError, AttributeError, AgyAccountError):
        return False
    return True


def prove(state_dir: Path) -> None:
    path = state_folder(state_dir) / PROVEN
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    path.touch(mode=0o600)
    os.utime(path)


def closed_since_proven(state_dir: Path) -> Set[str]:
    folder = state_folder(state_dir)
    proven = (folder / PROVEN).stat().st_mtime_ns if (folder / PROVEN).exists() else -1
    if not (folder / CLOSED).exists():
        return set()
    return {entry.name for entry in os.scandir(folder / CLOSED) if entry.stat().st_mtime_ns > proven}


def prune(state_dir: Path, live_pids: set) -> int:
    removed = 0
    try:
        entries = list(os.scandir(state_folder(state_dir)))
    except OSError:
        return 0
    for entry in entries:
        name = entry.name
        if name.endswith(".json"):
            stem = name[:-5]
        elif ".json." in name and name.endswith(".tmp"):
            stem = name.split(".json.", 1)[0]
        else:
            stem = ""
        if stem.isdigit() and int(stem) not in live_pids:
            if name.endswith(".json") and _close(Path(entry.path)):
                removed += 1
                continue
            try:
                os.unlink(entry.path)
                removed += 1
            except OSError:
                pass
    return removed


_CONV_CACHE_LOCK = threading.Lock()
_FILE_CACHE: Dict[str, Dict[str, Tuple[Tuple[int, int, int], float, Optional[Dict[str, Any]]]]] = {}
_CONV_CACHE: Dict[str, Tuple[Tuple[Any, ...], Dict[str, Dict[str, Any]]]] = {}


def cached_entries(folder: Path) -> List[Tuple[float, Dict[str, Any]]]:
    try:
        entries = [e for e in os.scandir(folder) if e.name.endswith(".json")]
    except OSError:
        return []
    key = os.fspath(folder)
    with _CONV_CACHE_LOCK:
        prev_files = dict(_FILE_CACHE.get(key) or {})
    next_files: Dict[str, Tuple[Tuple[int, int, int], float, Optional[Dict[str, Any]]]] = {}
    out: List[Tuple[float, Dict[str, Any]]] = []
    for e in entries:
        try:
            st = e.stat()
        except OSError:
            continue
        stat_key = (st.st_ino, st.st_size, st.st_mtime_ns)
        cached = prev_files.get(e.path)
        if cached is not None and cached[0] == stat_key:
            data = cached[2]
        else:
            try:
                with open(e.path, encoding="utf-8") as handle:
                    parsed = json.load(handle)
                data = parsed if isinstance(parsed, dict) else None
            except (OSError, ValueError):
                data = None
        next_files[e.path] = (stat_key, st.st_mtime, data)
        if data is not None:
            out.append((st.st_mtime, data))
    with _CONV_CACHE_LOCK:
        if len(_FILE_CACHE) > 16:
            _FILE_CACHE.clear()
        _FILE_CACHE[key] = next_files
    return out


def _conversation_index(folder: Path) -> Dict[str, Dict[str, Any]]:
    try:
        entries = [e for e in os.scandir(folder) if e.name.endswith(".json")]
    except OSError:
        return {}
    fp_items = []
    for e in entries:
        try:
            st = e.stat()
            fp_items.append((e.name, st.st_ino, st.st_size, st.st_mtime_ns))
        except OSError:
            continue
    fp_items.sort()
    fp = tuple(fp_items)
    key = os.fspath(folder)
    with _CONV_CACHE_LOCK:
        cached = _CONV_CACHE.get(key)
        if cached is not None and cached[0] == fp:
            return cached[1]
    by_conv: Dict[str, Dict[str, Any]] = {}
    for _mtime, data in cached_entries(folder):
        cid = data.get("conversation_id")
        if not isinstance(cid, str) or not cid:
            continue
        prev = by_conv.get(cid)
        if prev is None or (data.get("written_at") or 0) > (prev.get("written_at") or 0):
            by_conv[cid] = data
    with _CONV_CACHE_LOCK:
        if len(_CONV_CACHE) > 16:
            _CONV_CACHE.clear()
        _CONV_CACHE[key] = (fp, by_conv)
    return by_conv


def state_for_conversation(state_dir: Path, conversation_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not conversation_id:
        return None
    found = _conversation_index(state_folder(state_dir)).get(conversation_id)
    return dict(found) if found is not None else None
