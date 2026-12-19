
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from src.core.session_rotate.model import (
    CODE_HANDOFF_EMPTY, CODE_HANDOFF_MISSING, CODE_HANDOFF_OUTSIDE, CODE_HANDOFF_STALE, STEP_HANDOFF, RotateError,
)

HANDOFF_DIR = ".claude"
MIN_HANDOFF_BYTES = 200
PREVIOUS_ID_LABEL = "Previous conversation id:"
OLD_FILE_LABEL = "Old conversation file:"
SEARCH_LINE = (
    "The old conversation is large and may later be moved to the backup vault: "
    "search it with conversation_search(q=..., conversation_id=<id>) first "
    "(fallback only if DeepSearch is unavailable: rg --max-columns 400), never read it whole."
)


def default_handoff_path(working_dir: str, moment: Optional[datetime] = None) -> Path:
    stamp = (moment or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return Path(working_dir) / HANDOFF_DIR / f"handoff-rotation-{stamp}.md"


def resolve_given_path(raw: str, working_dir: str) -> Path:
    base = Path(os.path.realpath(working_dir))
    candidate = Path(raw).expanduser()
    candidate = candidate if candidate.is_absolute() else base / candidate
    resolved = Path(os.path.realpath(candidate))
    if resolved != base and base not in resolved.parents:
        raise RotateError(STEP_HANDOFF, CODE_HANDOFF_OUTSIDE, "the handoff file must be inside the session's working folder")
    if resolved.suffix.lower() not in (".md", ".txt"):
        raise RotateError(STEP_HANDOFF, CODE_HANDOFF_OUTSIDE, "the handoff file must be a .md or .txt file")
    return resolved


def check_file(path: Path, not_before: float, *, step: str = STEP_HANDOFF) -> None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        raise RotateError(step, CODE_HANDOFF_MISSING, f"no handoff file at {path}") from None
    except OSError as exc:
        raise RotateError(step, CODE_HANDOFF_MISSING, f"the handoff file could not be read: {exc.strerror or exc}") from exc
    if not path.is_file():
        raise RotateError(step, CODE_HANDOFF_MISSING, f"{path} is not a file")
    if stat.st_size == 0:
        raise RotateError(step, CODE_HANDOFF_EMPTY, f"the handoff file {path} is empty")
    if stat.st_size < MIN_HANDOFF_BYTES:
        raise RotateError(
            step,
            CODE_HANDOFF_EMPTY,
            f"the handoff file {path} is too small ({stat.st_size} bytes; minimum {MIN_HANDOFF_BYTES} bytes)",
        )
    if stat.st_mtime < not_before:
        raise RotateError(step, CODE_HANDOFF_STALE, f"the handoff file {path} was not written recently enough to be this one")


def file_ready(path: Path, not_before: float) -> bool:
    try:
        check_file(path, not_before)
    except RotateError:
        return False
    return True


def append_previous(path: Path, conversation_id: str, transcript: Optional[Path]) -> None:
    marker_line = f"{PREVIOUS_ID_LABEL} {conversation_id}"
    try:
        existing = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        existing = ""
    if marker_line in existing:
        return
    where = str(transcript) if transcript is not None else "(not found on disk; may be in the backup vault — search by conversation id)"
    block = (
        f"\n\n## Previous conversation\n"
        f"{marker_line}\n"
        f"{OLD_FILE_LABEL} {where}\n"
        f'Search: conversation_search(q="...", conversation_id="{conversation_id}") '
        f"(fallback if DeepSearch is unavailable: rg --max-columns 400 <term> {where})\n"
        f"{SEARCH_LINE}\n"
    )
    with path.open("a", encoding="utf-8") as handle:
        handle.write(block)


def handoff_request_prompt(path: Path) -> str:
    return (
        f"Write a handoff file at {path} so a fresh conversation can take over this work. Use these sections: goal, current "
        "state, open items, decisions and why, files and commands that matter, next steps, and your open Task Manager items "
        "by title and state. Be specific; the next conversation starts empty. Do not start any other work. "
        "When the file is saved, reply with the single word DONE."
    )


def pointer_prompt(path: Path, old_id: str, old_transcript: Optional[Path], marker: str) -> str:
    where = str(old_transcript) if old_transcript is not None else "(not found on disk; may be in the backup vault)"
    return (
        f"[{marker}] You were rotated into a fresh conversation. Read the handoff at {path} and continue from it. "
        f"For specifics from the previous conversation ({old_id}, file {where} — the old JSONL may later move to the backup vault), "
        f'call conversation_search(q="...", conversation_id="{old_id}") first '
        "(fallback only if DeepSearch is unavailable: rg --max-columns 400); do not read it whole. "
        "Re-claim your working Task Manager items (a /clear ends your claims), then carry on with the next steps."
    )


def fallback_prompt(path: Path, old_id: str, old_transcript: Optional[Path], marker: str, step: str) -> str:
    return pointer_prompt(path, old_id, old_transcript, f"{marker} recovery") + f" (The automatic rotation stopped at {step}; this prompt repeats the pointer.)"
