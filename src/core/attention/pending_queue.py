
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Tuple

from src.core.attention.transcript_records import (
    ENQUEUE_OPERATION,
    DEQUEUE_OPERATION,
    POP_ALL_OPERATION,
    REMOVE_OPERATION,
    TASK_NOTIFICATION_MARKER,
    retired_ids,
)

MAX_PENDING: int = 256

_DIGEST_BYTES: int = 16


@dataclass(frozen=True)
class PendingEntry:

    key: bytes
    ids: Tuple[str, ...]
    is_notice: bool
    stamp: Optional[datetime]
    offset: int


def _fingerprint(content: str) -> bytes:
    return hashlib.blake2b(content.encode("utf-8", "replace"), digest_size=_DIGEST_BYTES).digest()


@dataclass
class PendingQueue:

    entries: List[PendingEntry] = field(default_factory=list)

    def apply(self, record_op: object, content: object, stamp: Optional[datetime], offset: int = 0) -> None:
        if record_op == POP_ALL_OPERATION:
            self.entries.clear()
        elif record_op == DEQUEUE_OPERATION:
            self._dequeue()
        elif not isinstance(content, str):
            return
        elif record_op == ENQUEUE_OPERATION:
            self.entries.append(self._entry(content, stamp, offset))
            del self.entries[:-MAX_PENDING]
        elif record_op == REMOVE_OPERATION:
            self._remove(content)

    def _dequeue(self) -> None:
        if self.entries:
            del self.entries[-1]

    @staticmethod
    def _entry(content: str, stamp: Optional[datetime], offset: int) -> PendingEntry:
        is_notice = content.lstrip().startswith(TASK_NOTIFICATION_MARKER)
        ids = tuple(retired_ids(content)) if is_notice else ()
        return PendingEntry(_fingerprint(content), ids, is_notice, stamp, offset)

    def _remove(self, content: str) -> None:
        target = self._entry(content, None, 0)
        for index in range(len(self.entries) - 1, -1, -1):
            if self.entries[index].key == target.key:
                del self.entries[index]
                return
        if not (target.is_notice and target.ids):
            return
        for index in range(len(self.entries) - 1, -1, -1):
            if self.entries[index].is_notice and set(target.ids) & set(self.entries[index].ids):
                del self.entries[index]
                return

    def newest_notice_stamp(self, min_offset: int = 0) -> Optional[datetime]:
        stamps = [e.stamp for e in self.entries if e.is_notice and e.stamp is not None and e.offset >= min_offset]
        return max(stamps) if stamps else None

    def trim(self, horizon: int) -> None:
        self.entries = [item for item in self.entries if item.offset >= horizon]
