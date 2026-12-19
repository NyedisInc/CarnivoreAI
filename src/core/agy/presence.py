
from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from src.core.session_transcript_presence import ConversationPresence


def holds(conversation_id: str, home: Path) -> bool:
    from src.core.agy import transcripts

    return transcripts.store_path(conversation_id, home) is not None or transcripts.transcript_path(conversation_id, home) is not None


def agy_conversation_presence(conversation_id: Optional[str], *, agy_home: Optional[str] = None) -> "ConversationPresence":
    from src.core.agy import transcripts as agy_transcripts
    from src.core.session_transcript_presence import CONVERSATION_ABSENT, CONVERSATION_PRESENT, CONVERSATION_UNCHECKED, ConversationPresence

    if not agy_transcripts.valid_id(conversation_id):
        return ConversationPresence(CONVERSATION_UNCHECKED, detail="no canonical agy conversation id to look for, so agy's store was not searched")
    home = Path(agy_home) if agy_home else agy_transcripts.AGY_HOME
    if not os.access(home / "brain", os.R_OK | os.X_OK):
        return ConversationPresence(CONVERSATION_UNCHECKED, detail=f"agy's store at {home} could not be read, so whether this conversation still exists could not be determined")
    found = agy_transcripts.transcript_path(str(conversation_id), home)
    if found is not None:
        return ConversationPresence(CONVERSATION_PRESENT, path=found)
    store = agy_transcripts.store_path(str(conversation_id), home)
    if store is not None:
        return ConversationPresence(CONVERSATION_PRESENT, path=store)
    return ConversationPresence(CONVERSATION_ABSENT, detail=f"agy has neither a database nor a transcript for conversation {conversation_id} under {home}, so it cannot be resumed")


def offloaded_absence(conversation_uuid: Optional[str], agy_home: Optional[str]) -> "Optional[ConversationPresence]":
    from pathlib import Path as _Path

    from src.core.agy import transcripts as agy_transcripts
    from src.core.session_transcript_presence import CONVERSATION_ABSENT

    if not agy_transcripts.valid_id(conversation_uuid):
        return None
    try:
        from src.config import settings
        from src.core.backup_health import offloaded_marker

        marker = offloaded_marker.read(_Path(settings.get_state_dir()), quiet=True)
    except (OSError, ValueError, ImportError):
        return None
    if marker.unreadable or str(conversation_uuid) not in marker.rows:
        return None
    found = agy_conversation_presence(conversation_uuid, agy_home=agy_home)
    return found if found.outcome == CONVERSATION_ABSENT else None
