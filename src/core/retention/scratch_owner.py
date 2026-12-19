
from __future__ import annotations

import hashlib
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, Optional, Set, Tuple

import structlog

logger = structlog.get_logger()

NUMBERED_FOLDER = re.compile(r"^\d{12}$")
_SCRATCH_PATH = re.compile(rb"/claude-\d+/s/(\d{12})/scratchpad")
_CHUNK = 8 * 1024 * 1024
_OVERLAP = 160
LSOF_TIMEOUT_SECONDS = 20


def folder_id(conversation_uuid: str) -> str:
    return "%012d" % (int(hashlib.sha256(conversation_uuid.encode()).hexdigest()[:16], 16) % 10**12)


@dataclass(frozen=True)
class ConversationBook:

    kept: FrozenSet[str] = frozenset()
    known: FrozenSet[str] = frozenset()
    transcripts: Dict[str, Path] = field(default_factory=dict)
    complete: bool = True


_SCAN_CACHE: Dict[Tuple[str, int, int], FrozenSet[str]] = {}


def scratch_ids_in(path: Path) -> Optional[FrozenSet[str]]:
    try:
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key in _SCAN_CACHE:
            return _SCAN_CACHE[key]
        found: Set[str] = set()
        tail = b""
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(_CHUNK)
                if not chunk:
                    break
                data = tail + chunk
                found.update(m.decode() for m in _SCRATCH_PATH.findall(data))
                tail = data[-_OVERLAP:]
    except OSError as exc:
        logger.warning("retention_scratch_transcript_unreadable", path=str(path), error=str(exc))
        return None
    for stale in [k for k in _SCAN_CACHE if k[0] == key[0]]:
        del _SCAN_CACHE[stale]
    _SCAN_CACHE[key] = frozenset(found)
    return _SCAN_CACHE[key]


@dataclass(frozen=True)
class OwnerEvidence:

    running: FrozenSet[str]
    kept: FrozenSet[str]
    known: FrozenSet[str]


def _ids_of(uuids: Iterable[str], book: ConversationBook, need_transcript: bool) -> Tuple[Optional[FrozenSet[str]], str]:
    ids: Set[str] = set()
    for uuid in sorted(uuids):
        ids.update((uuid, folder_id(uuid)))
        transcript = book.transcripts.get(uuid)
        if transcript is None:
            if need_transcript:
                return None, f"no transcript was found for running session {uuid}"
            continue
        named = scratch_ids_in(transcript)
        if named is None:
            return None, f"the transcript of session {uuid} could not be read"
        ids |= named
    return frozenset(ids), ""


def gather(live: Optional[Set[str]], book: Optional[ConversationBook]) -> Tuple[Optional[OwnerEvidence], str]:
    if live is None:
        return None, "running sessions could not be read"
    if book is None:
        return None, "the list of Carnivore sessions could not be read"
    if not book.complete:
        return None, "a transcript folder could not be listed, so a running session's folders could not be read"
    running, why = _ids_of(live, book, need_transcript=True)
    if running is None:
        logger.warning("retention_scratch_transcript_missing", detail=why)
        return None, why
    kept, why = _ids_of(book.kept, book, need_transcript=False)
    if kept is None:
        logger.warning("retention_scratch_transcript_missing", detail=why)
        return None, why
    known = frozenset(book.known | set(live)) | frozenset(folder_id(u) for u in book.known | set(live))
    return OwnerEvidence(running, kept, known), ""


def refusal(name: str, evidence: Optional[OwnerEvidence], why_none: str) -> Optional[str]:
    if evidence is None:
        return f"kept: {why_none}"
    if name in evidence.running:
        return "kept: its conversation is running"
    if name in evidence.kept:
        return "kept: its session is still in Carnivore (asleep or closed), an agent may wake and expect these files"
    if name not in evidence.known:
        return "kept: owner unknown, no conversation matches this folder"
    return None


_open_cache: Tuple[float, str, Optional[FrozenSet[str]]] = (0.0, "", frozenset())


def open_folders(root: Path, ttl: float = 30.0) -> Optional[FrozenSet[str]]:
    global _open_cache
    now = time.monotonic()
    if _open_cache[1] == str(root) and 0 <= now - _open_cache[0] < ttl:
        return _open_cache[2]
    keys: Optional[Set[str]] = set()
    try:
        done = subprocess.run(["lsof", "-n", "-P", "-w", "-Fn"], capture_output=True, timeout=LSOF_TIMEOUT_SECONDS, check=False)
        out = done.stdout
        if done.returncode != 0:
            logger.warning("retention_scratch_lsof_failed", code=done.returncode)
            keys = None
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("retention_scratch_lsof_failed", error=str(exc))
        keys, out = None, b""
    if keys is not None:
        prefix = (str(root) + "/").encode()
        for line in out.splitlines():
            if line.startswith(b"n") and line[1:].startswith(prefix):
                parts = line[1 + len(prefix):].decode(errors="replace").split("/")
                if len(parts) >= 2:
                    keys.add("/".join(parts[:2]))
    result = None if keys is None else frozenset(keys)
    _open_cache = (now, str(root), result)
    return result
