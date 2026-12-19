
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import structlog

from src.core.db import DatastoreUnreadableError, connect, db_path_for
from src.core.lineage import graph as lineage_graph
from src.core.session_conversations.classify import read_head
from src.core.session_notes_store import SessionNotesUnavailable, read_note
from src.core.stream_redactor import redact_whole
from src.core.transcript_source.recent_messages import Message, extract_recent_messages, recent_from_lines

logger = structlog.get_logger()

COMPACT_CHUNK_BYTES = 256 * 1024
MAX_COMPACT_SCAN_BYTES = 16 * 1024 * 1024
MAX_CARRY_BYTES = 2 * 1024 * 1024
MAX_TAIL_SCAN_BYTES = 8 * 1024 * 1024
RECENT_MESSAGE_LIMIT = 16
RECENT_MESSAGE_CHARS = 1200
MAX_COMPACT_CHARS = 8000
MAX_EDITED_FILES = 25
MAX_GIT_STATUS_LINES = 40
GIT_TIMEOUT_S = 2.0
MAX_NOTE_CHARS = 4000
GROUNDING_HEADING = "## Server-Extracted Grounding"

_EDIT_TOOLS = frozenset({
    "Edit", "Write", "MultiEdit", "NotebookEdit",
    "edit_file", "write_file", "write_to_file", "replace_file_content", "multi_replace_file_content",
})
_PATH_KEYS = ("file_path", "path", "notebook_path", "Path", "TargetFile")


@dataclass(frozen=True)
class TaskClaim:

    item_id: int
    title: str
    state: str


@dataclass(frozen=True)
class GitSnapshot:

    branch: str
    head: str
    status_lines: List[str] = field(default_factory=list)
    log_lines: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ExtractedContext:

    first_prompt: str = ""
    started_at: Optional[str] = None
    compaction_summary: str = ""
    recent_messages: List[Message] = field(default_factory=list)
    edited_files: List[str] = field(default_factory=list)
    working_items: List[TaskClaim] = field(default_factory=list)
    git: Optional[GitSnapshot] = None
    session_note: str = ""
    lineage: List[Dict[str, Any]] = field(default_factory=list)


def _extract_content_text(record: Dict[str, Any]) -> str:
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if p).strip()
    return ""


def find_latest_compaction_summary(
    transcript: Path,
    *,
    max_scan_bytes: int = MAX_COMPACT_SCAN_BYTES,
    chunk_bytes: int = COMPACT_CHUNK_BYTES,
    max_chars: int = MAX_COMPACT_CHARS,
) -> str:
    try:
        with transcript.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            if size == 0:
                return ""
            pos = size
            scanned = 0
            carry = b""
            while pos > 0 and scanned < max_scan_bytes:
                read_size = min(chunk_bytes, pos, max_scan_bytes - scanned)
                pos -= read_size
                scanned += read_size
                handle.seek(pos)
                data = handle.read(read_size) + carry
                lines = data.split(b"\n")
                if pos > 0:
                    carry = lines[0] if len(lines[0]) <= MAX_CARRY_BYTES else b""
                    lines = lines[1:]
                else:
                    carry = b""
                for raw in reversed(lines):
                    if b"isCompactSummary" not in raw:
                        continue
                    try:
                        rec = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(rec, dict) and rec.get("isCompactSummary") is True:
                        text = _extract_content_text(rec)
                        if text:
                            return text[:max_chars] + ("\n...(truncated)" if len(text) > max_chars else "")
    except OSError as exc:
        logger.debug("session_rotate_compact_scan_failed", path=str(transcript), error=str(exc))
    return ""


def _read_bounded_tail_lines(transcript: Path, max_bytes: int = MAX_TAIL_SCAN_BYTES) -> List[str]:
    with transcript.open("rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        start = max(0, size - max_bytes)
        handle.seek(start)
        chunk = handle.read(size - start)
    parts = chunk.split(b"\n")
    if start > 0 and parts:
        parts = parts[1:]
    return [p.decode("utf-8", errors="replace") for p in parts]


def _extract_edited_files_from_lines(lines: Sequence[str], cap: int = MAX_EDITED_FILES) -> List[str]:
    found: List[str] = []
    seen: set[str] = set()
    for line in reversed(lines):
        if '"tool_use"' not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        content = (rec.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for block in reversed(content):
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if block.get("name") not in _EDIT_TOOLS:
                continue
            inp = block.get("input")
            if not isinstance(inp, dict):
                continue
            for key in _PATH_KEYS:
                val = inp.get(key)
                if isinstance(val, str) and val.strip() and val.strip() not in seen:
                    clean_path = val.strip()
                    seen.add(clean_path)
                    found.append(clean_path)
                    if len(found) >= cap:
                        return found
                    break
    return found


def extract_recent_and_files(
    transcript: Path,
    *,
    limit: int = RECENT_MESSAGE_LIMIT,
    chars: int = RECENT_MESSAGE_CHARS,
    max_tail_bytes: int = MAX_TAIL_SCAN_BYTES,
) -> Tuple[List[Message], List[str]]:
    try:
        size = transcript.stat().st_size
    except OSError:
        return [], []
    try:
        tail_lines = _read_bounded_tail_lines(transcript, max_tail_bytes)
        edited = _extract_edited_files_from_lines(tail_lines)
        if size <= max_tail_bytes:
            messages = extract_recent_messages(transcript, limit=limit, chars=chars)
        else:
            messages = recent_from_lines(tail_lines, limit=limit, chars=chars)
        return messages, edited
    except OSError as exc:
        logger.debug("session_rotate_recent_extract_failed", path=str(transcript), error=str(exc))
        return [], []


def read_git_snapshot(working_dir: str, *, timeout_s: float = GIT_TIMEOUT_S) -> Optional[GitSnapshot]:
    try:
        status_proc = subprocess.run(
            ["git", "status", "--short", "--branch"],
            cwd=working_dir,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if status_proc.returncode != 0:
            return None
        raw_status = [line for line in status_proc.stdout.splitlines() if line.strip()]
        branch = ""
        status_lines: List[str] = []
        for line in raw_status:
            if line.startswith("## "):
                branch = line[3:].strip()
            else:
                status_lines.append(line)
        log_proc = subprocess.run(
            ["git", "log", "-n", "5", "--oneline"],
            cwd=working_dir,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        log_lines = [line.strip() for line in log_proc.stdout.splitlines() if line.strip()] if log_proc.returncode == 0 else []
        head = log_lines[0].split(" ", 1)[0] if log_lines else ""
        return GitSnapshot(
            branch=branch or "(unknown)",
            head=head or "(no commits)",
            status_lines=status_lines[:MAX_GIT_STATUS_LINES],
            log_lines=log_lines,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _read_db_facts(
    state_dir: Optional[Path],
    *,
    session_uuid: Optional[str],
    session_id: Optional[str],
    conversation_id: Optional[str],
) -> Tuple[List[TaskClaim], str, List[Dict[str, Any]]]:
    if state_dir is None:
        return [], "", []
    db_file = db_path_for(state_dir)
    if not db_file.exists():
        return [], "", []

    claims: List[TaskClaim] = []
    note_body = ""
    lineage_rows: List[Dict[str, Any]] = []

    try:
        with closing(connect(db_file, create=False)) as conn:
            keys = [k for k in (session_uuid, session_id) if k]
            if keys:
                try:
                    has_work = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'work_items'"
                    ).fetchone()
                    if has_work:
                        placeholders = ",".join("?" for _ in keys)
                        rows = conn.execute(
                            "SELECT id, COALESCE(NULLIF(title, ''), text) AS label, state "
                            f"FROM work_items WHERE deleted = 0 AND claude_working = 1 AND claude_working_by IN ({placeholders}) "
                            "ORDER BY updated_at, id",
                            tuple(keys),
                        ).fetchall()
                        seen_ids: set[int] = set()
                        for row in rows:
                            item_id = int(row[0])
                            if item_id in seen_ids:
                                continue
                            seen_ids.add(item_id)
                            claims.append(TaskClaim(item_id=item_id, title=str(row[1] or "")[:120], state=str(row[2] or "open")))
                except sqlite3.Error as exc:
                    logger.debug("session_rotate_work_items_read_failed", error=str(exc))

            if session_uuid:
                try:
                    note = read_note(conn, session_uuid)
                    if note.body.strip():
                        note_body = note.body.strip()[:MAX_NOTE_CHARS]
                except (SessionNotesUnavailable, sqlite3.Error) as exc:
                    logger.debug("session_rotate_note_read_failed", error=str(exc))

            if session_uuid:
                try:
                    if lineage_graph.ready(conn):
                        lineage_rows = lineage_graph.previous_conversations(conn, session_uuid, current_id=conversation_id)
                except sqlite3.Error as exc:
                    logger.debug("session_rotate_lineage_read_failed", error=str(exc))
    except (DatastoreUnreadableError, sqlite3.Error, OSError) as exc:
        logger.debug("session_rotate_db_facts_failed", error=str(exc))

    return claims, note_body, lineage_rows


def extract_context(
    *,
    working_dir: str,
    transcript_path: Optional[Path],
    conversation_id: Optional[str],
    session_id: Optional[str] = None,
    session_uuid: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> ExtractedContext:
    first_prompt = ""
    started_at: Optional[str] = None
    compaction_summary = ""
    recent_messages: List[Message] = []
    edited_files: List[str] = []

    if transcript_path is not None and transcript_path.is_file():
        head = read_head(transcript_path)
        first_prompt = head.first_prompt
        started_at = head.started_at
        compaction_summary = find_latest_compaction_summary(transcript_path)
        recent_messages, edited_files = extract_recent_and_files(transcript_path)

    claims, note_body, lineage_rows = _read_db_facts(
        state_dir,
        session_uuid=session_uuid,
        session_id=session_id,
        conversation_id=conversation_id,
    )
    git_snap = read_git_snapshot(working_dir) if working_dir and Path(working_dir).is_dir() else None

    return ExtractedContext(
        first_prompt=first_prompt,
        started_at=started_at,
        compaction_summary=compaction_summary,
        recent_messages=recent_messages,
        edited_files=edited_files,
        working_items=claims,
        git=git_snap,
        session_note=note_body,
        lineage=lineage_rows,
    )


def _redact(text: str) -> str:
    return redact_whole(text) if text else text


def render_grounding_section(ctx: ExtractedContext) -> str:
    parts: List[str] = [GROUNDING_HEADING, ""]

    parts.append("### Active Task Manager Claims (Re-claim After /clear)")
    if ctx.working_items:
        for claim in ctx.working_items:
            parts.append(f"- Item #{claim.item_id} [{claim.state}]: {_redact(claim.title)}")
    else:
        parts.append("- None claimed at rotation time.")
    parts.append("")

    if ctx.session_note:
        parts.append("### Session Notes")
        parts.append(_redact(ctx.session_note))
        parts.append("")

    if ctx.git is not None:
        parts.append("### Git State")
        parts.append(f"- Branch: `{_redact(ctx.git.branch)}`")
        parts.append(f"- HEAD: `{_redact(ctx.git.head)}`")
        if ctx.git.log_lines:
            parts.append("- Recent commits:")
            for line in ctx.git.log_lines:
                parts.append(f"  - `{_redact(line)}`")
        if ctx.git.status_lines:
            parts.append("- Working tree changes:")
            for line in ctx.git.status_lines:
                parts.append(f"  - `{_redact(line)}`")
        else:
            parts.append("- Working tree: clean")
        parts.append("")

    if ctx.edited_files:
        parts.append("### Recently Edited / Written Files")
        for fpath in ctx.edited_files:
            parts.append(f"- `{_redact(fpath)}`")
        parts.append("")

    if ctx.lineage:
        parts.append("### Ancestor Conversations")
        for edge in ctx.lineage[:15]:
            parts.append(f"- `{edge.get('parent_id', '')}` (via `{edge.get('edge_kind', '')}`, at `{edge.get('created_at', '')}`)")
        parts.append("")

    return "\n".join(parts).rstrip() + "\n"


def render_fast_handoff(
    ctx: ExtractedContext,
    *,
    working_dir: str,
    conversation_id: Optional[str],
    tmux_name: Optional[str] = None,
    generated_at: Optional[datetime] = None,
) -> str:
    stamp = (generated_at or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines: List[str] = [
        "# Session Rotation Handoff (Server-Extracted)",
        "",
        f"- Generated: `{stamp}`",
        f"- Session: `{tmux_name or '(unknown)'}`",
        f"- Working directory: `{working_dir}`",
        f"- Rotated conversation: `{conversation_id or '(unknown)'}`",
    ]
    if ctx.started_at:
        lines.append(f"- Conversation started: `{ctx.started_at}`")
    lines.append("")

    lines.append("## Original Goal / Opening Prompt")
    lines.append(_redact(ctx.first_prompt) if ctx.first_prompt else "(Opening prompt not available in transcript head.)")
    lines.append("")

    if ctx.compaction_summary:
        lines.append("## Latest Compaction Summary")
        lines.append(_redact(ctx.compaction_summary))
        lines.append("")

    lines.append(render_grounding_section(ctx).rstrip())
    lines.append("")

    lines.append("## Recent Conversation Exchanges")
    if ctx.recent_messages:
        for msg in ctx.recent_messages:
            lines.append(f"### {msg.role}")
            lines.append(_redact(msg.text))
            lines.append("")
    else:
        lines.append("(No recent user/assistant exchanges were readable from the transcript tail.)")
        lines.append("")

    body = "\n".join(lines).rstrip() + "\n"
    return redact_whole(body)


def write_fast_handoff(
    target: Path,
    *,
    working_dir: str,
    transcript_path: Optional[Path],
    conversation_id: Optional[str],
    session_id: Optional[str] = None,
    session_uuid: Optional[str] = None,
    tmux_name: Optional[str] = None,
    state_dir: Optional[Path] = None,
    generated_at: Optional[datetime] = None,
) -> ExtractedContext:
    ctx = extract_context(
        working_dir=working_dir,
        transcript_path=transcript_path,
        conversation_id=conversation_id,
        session_id=session_id,
        session_uuid=session_uuid,
        state_dir=state_dir,
    )
    rendered = render_fast_handoff(
        ctx,
        working_dir=working_dir,
        conversation_id=conversation_id,
        tmux_name=tmux_name,
        generated_at=generated_at,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return ctx


def append_grounding(
    target: Path,
    *,
    working_dir: str,
    transcript_path: Optional[Path],
    conversation_id: Optional[str],
    session_id: Optional[str] = None,
    session_uuid: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> None:
    try:
        existing = target.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        existing = ""
    if GROUNDING_HEADING in existing:
        return
    ctx = extract_context(
        working_dir=working_dir,
        transcript_path=transcript_path,
        conversation_id=conversation_id,
        session_id=session_id,
        session_uuid=session_uuid,
        state_dir=state_dir,
    )
    block = "\n\n" + redact_whole(render_grounding_section(ctx))
    with target.open("a", encoding="utf-8") as handle:
        handle.write(block)
