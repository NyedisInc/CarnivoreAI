
from __future__ import annotations

import re
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from src.plugins.sdk import work
from src.plugins.taskmanager import board
from src.plugins.taskmanager.rules import OWNER_ROLE, TaskManagerInvalid

BOARD = "board"
FILE = "file"
KINDS = (BOARD, FILE)
MAX_REF = 200
_REF_PATTERNS = {BOARD: re.compile(r"^[A-Za-z0-9._-]{1,150}@r[0-9]{1,6}$"), FILE: re.compile(r"^[0-9a-f]{8}$")}

Seen = Set[Tuple[str, str]]


def board_ref(slug: str, revision: str) -> str:
    return f"{slug}@{revision}"


def check_ref(kind: str, ref: str) -> str:
    pattern = _REF_PATTERNS.get(kind)
    if pattern is None or not isinstance(ref, str) or len(ref) > MAX_REF or not pattern.match(ref):
        raise TaskManagerInvalid(f"a {kind} ref is {'<slug>@r<revision>' if kind == BOARD else 'an 8 character file id'}")
    return ref


def entries(thread: Iterable[dict]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for message in thread:
        base = {"message_id": message.get("id"), "at": message.get("created_at"), "author": message.get("author")}
        card = message.get(board.KEY)
        if card:
            out.append({**base, "kind": BOARD, "ref": board_ref(card["slug"], card["revision"]), "name": card.get("title", ""),
                        "slug": card["slug"], "revision": card["revision"]})
        for attached in message.get("files") or []:
            out.append({**base, "kind": FILE, "ref": attached["id"], "name": attached.get("name", ""), "file_id": attached["id"],
                        "mime": attached.get("mime", ""), "image": bool(attached.get("image")), "artifact": False})
        page = message.get("artifact")
        if page:
            out.append({**base, "kind": FILE, "ref": page["id"], "name": page.get("title", ""), "file_id": page["id"], "mime": "text/html",
                        "image": False, "artifact": True})
    return out


def _is_new(entry: Dict[str, Any], seen: Seen) -> bool:
    return entry["author"] != OWNER_ROLE and (entry["kind"], entry["ref"]) not in seen


def wire(thread: Iterable[dict], seen: Seen) -> Optional[Dict[str, int]]:
    return _counts(entries(thread), seen)


def _counts(found: List[Dict[str, Any]], seen: Seen) -> Optional[Dict[str, int]]:
    if not found:
        return None
    total: Dict[str, Set[str]] = {BOARD: set(), FILE: set()}
    fresh: Dict[str, Set[str]] = {BOARD: set(), FILE: set()}
    for entry in found:
        total[entry["kind"]].add(entry["ref"])
        if _is_new(entry, seen):
            fresh[entry["kind"]].add(entry["ref"])
    return {"boards": len(total[BOARD]), "boards_new": len(fresh[BOARD]), "files": len(total[FILE]), "files_new": len(fresh[FILE])}


def seen_refs(conn: sqlite3.Connection, viewer: str = OWNER_ROLE) -> Seen:
    return {(r[0], r[1]) for r in conn.execute(f"SELECT kind, ref FROM {work.tables.VIEWED} WHERE viewer = ?", (viewer,))}


def mark(conn: sqlite3.Connection, viewer: str, kind: str, ref: str, now: float) -> None:
    conn.execute(f"INSERT INTO {work.tables.VIEWED} (viewer, kind, ref, viewed_at) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT (viewer, kind, ref) DO UPDATE SET viewed_at = excluded.viewed_at", (viewer, kind, ref, now))


def opened_at(conn: sqlite3.Connection, viewer: str, kind: str, ref: str) -> Optional[float]:
    row = conn.execute(f"SELECT viewed_at FROM {work.tables.VIEWED} WHERE viewer = ? AND kind = ? AND ref = ?", (viewer, kind, ref)).fetchone()
    return None if row is None else float(row[0])


def like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def viewed_at_of(conn: sqlite3.Connection, viewer: str = OWNER_ROLE) -> Dict[Tuple[str, str], float]:
    return {(r[0], r[1]): float(r[2]) for r in conn.execute(f"SELECT kind, ref, viewed_at FROM {work.tables.VIEWED} WHERE viewer = ?", (viewer,))}


def annotate(conn: sqlite3.Connection, items: Iterable[Dict[str, Any]]) -> None:
    pending = [(item, entries(item["thread"])) for item in items if item.get("thread")]
    if not any(found for _, found in pending):
        return
    seen = seen_refs(conn)
    for item, found in pending:
        if found:
            item["attached"] = _counts(found, seen)
