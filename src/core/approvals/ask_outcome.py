
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Awaitable, Callable, Dict, Iterable, Optional, Tuple

import structlog

logger = structlog.get_logger()

ANSWERED_PREFIXES: Tuple[str, ...] = ("The user answered", "Your questions have been answered")
TAIL_BYTES: int = 256 * 1024
PROOF_SECONDS: float = 6.0
POLL_SECONDS: float = 0.25

Confirm = Callable[[str], Awaitable[Optional[bool]]]


def outcome_in_lines(lines: Iterable[bytes], tool_use_id: str) -> Optional[bool]:
    found: Optional[bool] = None
    for raw in lines:
        if tool_use_id.encode() not in raw:
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        content = (record.get("message") or {}).get("content") if isinstance(record, dict) else None
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("tool_use_id") == tool_use_id:
                found = _taken(block)
    return found


def _taken(block: Dict[str, object]) -> bool:
    if block.get("is_error"):
        return False
    content = block.get("content")
    if isinstance(content, list):
        content = " ".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return isinstance(content, str) and content.startswith(ANSWERED_PREFIXES)


def read_outcome(path: Path, tool_use_id: str) -> Optional[bool]:
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - TAIL_BYTES))
            data = handle.read()
    except OSError as exc:
        logger.warning("ask_outcome_unreadable", error_type=type(exc).__name__)
        return None
    return outcome_in_lines(data.split(b"\n"), tool_use_id)


def transcript_confirm(locate: Callable[[], Optional[Path]], *, wait: float = PROOF_SECONDS) -> Confirm:
    async def confirm(tool_use_id: str) -> Optional[bool]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        while True:
            path = await asyncio.to_thread(locate)
            outcome = await asyncio.to_thread(read_outcome, path, tool_use_id) if path is not None else None
            if outcome is not None or loop.time() >= deadline:
                return outcome
            await asyncio.sleep(POLL_SECONDS)
    return confirm
