
from __future__ import annotations

import re
import sqlite3
from typing import Any, Dict, Optional

import structlog

from src.core.db import DatastoreUnreadableError
from src.core.timeline import prompts

log = structlog.get_logger(__name__)

_HEADER_RE = re.compile(r"\Acrosstalk from @[^\n]* thread (t-[\w-]+) msg (m-[\w-]+)\n")


def prove(text: str, session_uuid: str) -> Optional[Dict[str, str]]:
    if not session_uuid:
        return None
    shown = prompts.unwrap_pasted(text)[0]
    found = _HEADER_RE.match(shown)
    if found is None:
        return None
    from src.core.crosstalk import store  # noqa: PLC0415
    from src.core.crosstalk.delivery.dispatcher import envelope  # noqa: PLC0415

    try:
        message: Optional[Dict[str, Any]] = store.get(found.group(2))
    except (sqlite3.Error, DatastoreUnreadableError) as exc:
        log.warning("timeline_crosstalk_proof_unreadable", error=str(exc))
        return None
    if message is None or message.get("receiver_key") != session_uuid:
        return None
    sender = message.get("sender_name")
    return {"from": sender, "message_id": found.group(2)} if envelope(message).strip() == shown.strip() else None
