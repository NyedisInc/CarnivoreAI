
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Callable, Tuple

import structlog

from src.core.screens.alert import raise_new_screen_alert
from src.core.screens.capture import NewScreenCapture, Submit
from src.core.screens.store import DB_NAME, NewScreenStore

logger = structlog.get_logger(__name__)


def _scrub_stored(store: NewScreenStore) -> None:
    try:
        changed = store.scrub()
    except sqlite3.Error as exc:
        logger.warning("new_screens_scrub_failed", error_type=type(exc).__name__)
        return
    if changed:
        logger.info("new_screens_scrubbed", rows=changed)


def build_new_screen_capture(state_dir: Callable[[], Any], submit: Submit, alerts_on: Callable[[], bool]) -> Tuple[NewScreenCapture, Callable[[], Path]]:

    def path_of() -> Path:
        return Path(state_dir()) / DB_NAME

    store = NewScreenStore(path_of)
    submit(_scrub_stored, store)
    return NewScreenCapture(store, submit=submit, alert=raise_new_screen_alert, alerts_on=alerts_on), path_of
