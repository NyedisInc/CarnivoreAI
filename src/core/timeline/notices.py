
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from src.core.attention.transcript_records import TASK_NOTIFICATION_MARKER, tag_value
from src.core.subagents.workflow_ends import journal_workflow_ids

NOTICE_MARK: bytes = TASK_NOTIFICATION_MARKER.encode()
NOTICE_BLOCK_RE = re.compile(r"<task-notification>(.*?)</task-notification>", re.S)
TASK_ID_RE = re.compile(r"<task-id>\s*([^<\s]+)\s*</task-id>")
PARKED_NOTE_RE = re.compile(r"<note>\s*This agent stopped with background work of its own still running")
ASYNC_LAUNCH_TEXT: str = "Async agent launched"


@dataclass(frozen=True)
class NoticeBlock:

    task_ids: Tuple[Optional[str], ...]
    tool_use_id: Optional[str]
    status: Optional[str]
    parked: bool
    folders: Tuple[str, ...]


def notice_blocks(text: str) -> List[NoticeBlock]:
    blocks = []
    for body in NOTICE_BLOCK_RE.findall(text) or [text]:
        ids = tuple(TASK_ID_RE.findall(body)) or (tag_value(body, "task-id"),)
        blocks.append(NoticeBlock(ids, tag_value(body, "tool-use-id"), tag_value(body, "status"),
                                  PARKED_NOTE_RE.search(body) is not None, tuple(journal_workflow_ids(body))))
    return blocks


def is_notice_text(text: str) -> bool:
    return text.lstrip().startswith(TASK_NOTIFICATION_MARKER)
