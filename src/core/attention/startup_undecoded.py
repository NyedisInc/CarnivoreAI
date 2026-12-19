
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import structlog

from src.core import session_startup_gate as gate
from src.core.screens.catalog import FAMILY_CLAUDE, FEED_INBOX, READER_DIALOG_EXTRACT, register as register_screen

logger = structlog.get_logger()

UNDECODED_PASSES_BEFORE_WARNING: int = 3

DECODABLE_KINDS = frozenset({
    gate.SCREEN_TRUST, gate.SCREEN_EXTERNAL_IMPORTS, gate.SCREEN_MCP_SERVER, gate.SCREEN_BYPASS_PERMISSIONS,
    gate.SCREEN_DEV_CHANNELS, gate.SCREEN_CHROME, gate.SCREEN_EFFORT_NUDGE, gate.SCREEN_ACCOUNT_COPY,
})

for _kind in DECODABLE_KINDS:
    register_screen(_kind, family=FAMILY_CLAUDE, reader=READER_DIALOG_EXTRACT, feed=FEED_INBOX)

EVENT_NAME: str = "startup_screen_unrecognized"


class UndecodedStartupWatch:

    def __init__(self) -> None:
        self._passes: Dict[str, Tuple[tuple, str, int]] = {}
        self._warned: Dict[str, Tuple[tuple, str]] = {}

    def observe(self, session_id: str, instance: tuple, screen: Optional[Any], *, dialog: Optional[Any], family: str) -> bool:
        kind = getattr(screen, "kind", None)
        if screen is None or not screen.matched or kind not in DECODABLE_KINDS or dialog is not None:
            self._passes.pop(session_id, None)
            return False
        prior = self._passes.get(session_id)
        count = prior[2] + 1 if prior is not None and prior[0] == instance and prior[1] == kind else 1
        self._passes[session_id] = (instance, kind, count)
        if count < UNDECODED_PASSES_BEFORE_WARNING or self._warned.get(session_id) == (instance, kind):
            return False
        self._warned[session_id] = (instance, kind)
        logger.warning(EVENT_NAME, session_id=session_id, family=family, screen_kind=kind, passes=count,
                       hint="a known startup title is on screen but no dialog could be read; the CLI may have restyled it")
        return True

    def forget(self, session_id: str) -> None:
        self._passes.pop(session_id, None)
        self._warned.pop(session_id, None)
