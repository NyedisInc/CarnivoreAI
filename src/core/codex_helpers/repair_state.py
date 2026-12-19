
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import structlog

from src.core.codex_helpers import constants as K

logger = structlog.get_logger(__name__)


def _clean_attempts(value: object) -> List[dict]:
    if not isinstance(value, list):
        return []
    return [dict(a) for a in value if isinstance(a, dict) and isinstance(a.get("at"), (int, float))
            and not isinstance(a.get("at"), bool) and isinstance(a.get("outcome"), str)]


def _dropped(stored: object, kept: List[dict]) -> int:
    if stored is None:
        return 0
    return max(len(stored) - len(kept), 0) if isinstance(stored, list) else 1


def _valid_swap(swap: object) -> bool:
    return (isinstance(swap, dict) and all(isinstance(swap.get(k), str) and swap.get(k) for k in ("folder", "aside")))


NPM_JOURNAL_FIELDS = ("package_root", "native_root", "backup", "link", "link_target", "version", "target")


def _valid_npm(entry: object) -> bool:
    return (isinstance(entry, dict) and all(isinstance(entry.get(k), str) for k in NPM_JOURNAL_FIELDS)
            and bool(entry.get("package_root")) and bool(entry.get("backup")))


def _read_file(path: Path) -> Optional[dict]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("codex_repair_state_unreadable", path=str(path), error=str(exc))
        return None
    if not isinstance(raw, dict):
        logger.warning("codex_repair_state_unreadable", path=str(path), error="not a JSON object")
        return None
    return raw


class RepairState:

    def __init__(self, path: Optional[Path], clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._data: Dict[str, dict] = {"results": {}, "swap": {}, "history": {}, "npm": {}}
        if path is not None:
            raw = _read_file(path)
            if raw:
                self._adopt(raw)

    def _adopt(self, raw: dict) -> None:
        dropped = 0
        results, history = raw.get("results"), raw.get("history")
        if not isinstance(results, dict):
            dropped += results is not None
            results = {}
        if not isinstance(history, dict):
            dropped += history is not None
            history = {}
        for key in set(results) | set(history):
            disk_result = results.get(key)
            disk_result = disk_result if isinstance(disk_result, dict) else None
            disk = _clean_attempts(history.get(key))
            if not disk and disk_result is not None and key not in history:
                disk = [{"at": 0.0, "outcome": str(disk_result.get("outcome", K.REPAIR_FAILED))}]
            dropped += (key in results and disk_result is None) + _dropped(history.get(key), disk)
            self._merge_key(key, disk, disk_result)
        for name, valid in (("npm", _valid_npm), ("swap", _valid_swap)):
            journal = raw.get(name)
            usable = bool(journal) and valid(journal)
            dropped += bool(journal) and not usable
            self._data[name] = dict(journal) if usable else {}
        if dropped:
            logger.warning("codex_repair_state_entries_ignored", path=str(self._path), dropped=int(dropped))

    def _merge_key(self, key: str, disk: List[dict], disk_result: Optional[dict]) -> None:
        mine = self._attempts_locked(key)
        merged = {(a["at"], a["outcome"]): a for a in mine + disk}
        ordered = sorted(merged.values(), key=lambda a: a["at"])[-K.REPAIR_HISTORY_KEEP:]
        newest_disk = max((a["at"] for a in disk), default=-1.0)
        newest_mine = max((a["at"] for a in mine), default=-1.0)
        if disk_result is not None and (key not in self._data["results"] or newest_disk > newest_mine):
            self._data["results"][key] = disk_result
        if ordered:
            self._data["history"][key] = ordered

    def reload(self) -> None:
        with self._lock:
            self._merge_locked()

    def _save(self) -> bool:
        if self._path is None:
            return True
        tmp = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self._data, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as exc:
            logger.error("codex_repair_state_write_failed", path=str(self._path), error=str(exc))
            return False
        return True

    def result(self, key: str) -> Optional[dict]:
        with self._lock:
            return self._data["results"].get(key)

    def record(self, key: str, result: dict, ident: Optional[list] = None) -> None:
        with self._lock:
            self._merge_locked()
            entry = {"at": self._clock(), "outcome": str(result.get("outcome")), "did_not_hold": bool(result.get("did_not_hold"))}
            if ident is not None:
                entry["ident"] = list(ident)
            kept = self._attempts_locked(key) + [entry]
            self._data["results"][key] = result
            self._data["history"][key] = kept[-K.REPAIR_HISTORY_KEEP:]
            self._save()

    def _attempts_locked(self, key: str) -> List[dict]:
        found = list(self._data["history"].get(key) or [])
        legacy = self._data["results"].get(key)
        if not found and isinstance(legacy, dict):
            found = [{"at": 0.0, "outcome": str(legacy.get("outcome"))}]
        return found

    def attempts(self, key: str) -> List[dict]:
        with self._lock:
            return self._attempts_locked(key)

    def begin_swap(self, folder: str, aside: str) -> None:
        with self._lock:
            self._merge_locked()
            self._data["swap"] = {"folder": folder, "aside": aside}
            self._save()

    def end_swap(self) -> None:
        with self._lock:
            self._merge_locked()
            self._data["swap"] = {}
            self._save()

    def _merge_locked(self) -> None:
        if self._path is not None:
            raw = _read_file(self._path)
            if raw:
                self._adopt(raw)

    def begin_npm(self, entry: dict) -> bool:
        with self._lock:
            self._merge_locked()
            before = self._data["npm"]
            self._data["npm"] = dict(entry)
            if self._save():
                return True
            self._data["npm"] = before
            return False

    def end_npm(self) -> None:
        with self._lock:
            self._merge_locked()
            self._data["npm"] = {}
            self._save()

    def refresh_npm(self) -> None:
        if self._path is None:
            return
        with self._lock:
            raw = _read_file(self._path)
            if raw is not None:
                entry = raw.get("npm")
                self._data["npm"] = dict(entry) if _valid_npm(entry) else {}

    def pending_npm(self) -> Optional[dict]:
        with self._lock:
            return dict(self._data["npm"]) if self._data["npm"] else None

    def pending_swap(self) -> Optional[dict]:
        with self._lock:
            return dict(self._data["swap"]) if self._data["swap"] else None
