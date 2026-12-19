
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from src.core.timeline import index_read
from src.core.timeline.reader_shadow import ReaderShadows
from src.core.timeline.shadow_worker import ShadowWorker

SKIP_UNINDEXED, SKIP_BEHIND, SKIP_MOVED, SKIP_QUEUE = "not_indexed", "index_behind", "file_moved", "queue_full"
EXCLUDE_UNREADABLE: str = "old_unreadable"


def begin(shadows: ReaderShadows, consumer: str, conv: str, parent: Path) -> Optional[int]:
    if not shadows.due(consumer, conv):
        return None
    try:
        return parent.stat().st_size
    except OSError:
        shadows.skip(consumer, SKIP_MOVED)
        return None


def snapshot(shadows: ReaderShadows, parent: Path, consumer: str) -> Optional[int]:
    if not shadows.enabled():
        return None
    try:
        return parent.stat().st_size
    except OSError:
        shadows.skip(consumer, SKIP_MOVED)
        return None


def book(shadows: ReaderShadows, consumer: str, conv: str) -> bool:
    return shadows.due(consumer, conv)


def still_at(parent: Path, size: int) -> bool:
    try:
        return parent.stat().st_size == size
    except OSError:
        return False


def at_rest(shadows: ReaderShadows, consumer: str, conv: str, parent: Path, size: int, state_dir: Path) -> bool:
    progress = index_read.file_progress(state_dir, conv)
    if progress is None or "main" not in progress:
        shadows.skip(consumer, SKIP_UNINDEXED)
        return False
    if progress["main"] < size:
        shadows.skip(consumer, SKIP_BEHIND)
        return False
    if progress["main"] > size or not still_at(parent, size):
        shadows.skip(consumer, SKIP_MOVED)
        return False
    return True


def hand_off(shadows: ReaderShadows, worker: ShadowWorker, consumer: str, job: Callable[[], None]) -> None:
    if not worker.submit(job):
        shadows.skip(consumer, SKIP_QUEUE)


def state_dir_of(given: Optional[Path]) -> Path:
    if given is not None:
        return given
    from src.config import settings  # noqa: PLC0415

    return Path(settings.get_state_dir())
