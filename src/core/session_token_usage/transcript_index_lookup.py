
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Sequence

from src.core.attention import fs_event_index
from src.core.claude_project_dirs import path_spellings
from src.core.claude_transcript_correlate import slugify_project_dir
from src.core.session_transcript_presence import (
    CONVERSATION_ABSENT,
    CONVERSATION_PRESENT,
    ConversationPresence,
    absent_detail,
)


def from_index(uuid: str, working_dir: Optional[str], roots: Sequence[Path]) -> Optional[ConversationPresence]:
    index = fs_event_index.current()
    name = f"{uuid}.jsonl"
    if index is None or not index.ready or fs_event_index.uuid_of(name) != uuid:
        return None
    named = [path for path in index.paths(uuid, fs_event_index.CLAUDE) if os.path.basename(path) == name]
    bases = [os.path.abspath(str(root)) for root in roots]
    for base in bases:
        here = [path for path in named if os.path.dirname(os.path.dirname(path)) == base]
        if len(here) == 1 and os.path.isfile(here[0]):
            return ConversationPresence(CONVERSATION_PRESENT, path=Path(here[0]))
        if here or not index.complete(base):
            return None
    slugs = {slugify_project_dir(spelling) for spelling in path_spellings(working_dir)}
    if any(os.path.exists(os.path.join(base, slug, name)) for base in bases for slug in slugs):
        return None
    return ConversationPresence(CONVERSATION_ABSENT, detail=absent_detail(uuid, roots[:1]))
