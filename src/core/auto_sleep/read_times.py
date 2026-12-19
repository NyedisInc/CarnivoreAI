
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional, Tuple

import structlog

from src.core.unique_tmp_path import unique_tmp_path

logger = structlog.get_logger()

READ_TIMES_SUFFIX = ".read_at.json"


def sidecar_path(unread_path: Path) -> Path:
    return unread_path.with_name(unread_path.stem + READ_TIMES_SUFFIX)


class ReadTimeLog:

    def __init__(
        self, path: Path, flagged: Iterable[str] = (), name_of: Callable[[str], str] = lambda k: k,
        *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._path = path
        self._clock = clock
        self._data: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._load()
        self._flagged = {k for k in flagged if not k.startswith("row:")}

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text())
        except (OSError, ValueError) as exc:
            logger.warning("unread_read_times_unreadable", error_type=type(exc).__name__)
            return
        if isinstance(raw, dict):
            self._data = {str(k): v for k, v in raw.items() if isinstance(v, str)}

    def _save(self) -> None:
        tmp: Optional[Path] = None
        with self._lock:
            try:
                snapshot = dict(self._data)
                self._path.parent.mkdir(parents=True, exist_ok=True)
                tmp = unique_tmp_path(self._path)
                with tmp.open("w") as f:
                    json.dump(snapshot, f)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        logger.debug("unread_read_times_fsync_unsupported")
                os.replace(str(tmp), str(self._path))
            except (OSError, ValueError, TypeError) as exc:
                logger.error("unread_read_times_save_failed", error_type=type(exc).__name__)
                if tmp is not None:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass

    def record(self, key: str) -> None:
        self._data[key] = self._clock().astimezone(timezone.utc).isoformat()
        self._save()

    def get(self, key: str) -> Optional[datetime]:
        raw = self._data.get(key)
        if raw is None:
            return None
        try:
            when = datetime.fromisoformat(raw)
        except ValueError:
            return None
        return when if when.tzinfo else when.replace(tzinfo=timezone.utc)

    def sync(self, flagged: Iterable[str], name_of: Callable[[str], str]) -> None:
        now_flagged = {k for k in flagged if not k.startswith("row:")}
        names = {name_of(k) for k in now_flagged}
        cleared = [k for k in self._flagged - now_flagged if name_of(k) not in names]
        self._flagged = now_flagged
        if cleared:
            stamp = self._clock().astimezone(timezone.utc).isoformat()
            for k in cleared:
                self._data[k] = stamp
            self._save()

    def keep_only(self, keep: Callable[[str], bool]) -> None:
        dead = [k for k in self._data if not keep(k)]
        if dead:
            for k in dead:
                self._data.pop(k, None)
            self._save()


def prune_to_live(log: ReadTimeLog, live: Iterable[Tuple[Optional[str], Optional[int]]]) -> None:
    named = [(name, epoch) for name, epoch in live if name]
    if not named:
        return
    keys = {f"{name}@{epoch}" for name, epoch in named if epoch is not None}
    bare = {name for name, epoch in named if epoch is None}
    log.keep_only(lambda k: k in keys or k in bare or k.rsplit("@", 1)[0] in bare)
