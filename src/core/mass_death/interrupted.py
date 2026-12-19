
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Set, Tuple

import structlog

from src.core.keymap.catalog_text import catalog_text
from src.core.mass_death import resume

logger = structlog.get_logger()

NOTE_KEY_WORKING = "session.interrupted.note_working"
NOTE_KEY_QUIET = "session.interrupted.note_quiet"
PREF_FIELD = "interruption_note_on_reopen"

Target = Tuple[str, Optional[bool]]

_ACCEPTING: Set[str] = set()
_ACCEPTING_LOCK = threading.Lock()


def note_for(was_working: Optional[bool]) -> str:
    return catalog_text(NOTE_KEY_WORKING if was_working is True else NOTE_KEY_QUIET)


def notes_enabled(read_preferences: Callable[[], Mapping[str, Any]]) -> bool:
    return read_preferences().get(PREF_FIELD) is not False


def schedule_notes(app_state: Any, targets: Iterable[Target]) -> int:
    count = 0
    for tmux_name, was_working in targets:
        if tmux_name:
            resume._schedule_note(app_state, tmux_name, note_for(was_working))
            count += 1
    return count


def quiet_reopen_handler(app_state: Any, read_preferences: Callable[[], Mapping[str, Any]]) -> Callable[[list], None]:
    def handle(targets: list) -> None:
        if not notes_enabled(read_preferences):
            logger.info("interruption_note_off", sessions=len(targets), preference=PREF_FIELD)
            return
        queued = schedule_notes(app_state, targets)
        logger.info("interruption_note_queued", sessions=queued, source="quiet_reopen")

    return handle


@contextmanager
def accepting(offer_id: str) -> Iterator[None]:
    with _ACCEPTING_LOCK:
        _ACCEPTING.add(offer_id)
    try:
        yield
    finally:
        with _ACCEPTING_LOCK:
            _ACCEPTING.discard(offer_id)


def any_accepting() -> bool:
    with _ACCEPTING_LOCK:
        return bool(_ACCEPTING)
