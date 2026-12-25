from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Set, Tuple
from urllib.parse import unquote, urlparse

import structlog

from src.core.stats.store_port import StatsStoreLike

logger = structlog.get_logger()

MAX_TITLE_CHARS = 56
_MAX_SCAN_LINES = 32
_MAX_SCAN_BYTES = 65_536
_MAX_FILE_CACHE = 4096
CURSOR_CACHE_SECONDS = 300.0

_cache_lock = threading.Lock()
_claude_file_cache: Dict[str, Tuple[int, int, Optional[str]]] = {}
_codex_home_cache: Dict[str, Tuple[Tuple[Tuple[str, int, int], ...], Dict[str, str]]] = {}
_agy_home_cache: Dict[str, Tuple[Tuple[int, int], Dict[str, str], Dict[str, str]]] = {}
_cursor_cache: Dict[str, Tuple[float, int, List[Tuple[str, str, str]]]] = {}


def forget() -> None:
    with _cache_lock:
        _claude_file_cache.clear()
        _codex_home_cache.clear()
        _agy_home_cache.clear()
        _cursor_cache.clear()


_SLASH_CMD_RE = re.compile(r"^/[a-zA-Z0-9_-]+(?:\s|$)")
_BRACKET_DISPATCH_RE = re.compile(r"^\[[A-Z0-9_ -]{3,}\]")


def _is_prompt_like(raw: Optional[str]) -> bool:
    if not raw or not isinstance(raw, str):
        return False
    first_line = raw.strip().splitlines()[0].strip() if raw.strip() else ""
    if not first_line:
        return False
    return (
        first_line.startswith("<")
        or first_line.startswith("# ")
        or first_line.startswith("## ")
        or bool(_SLASH_CMD_RE.match(first_line))
        or bool(_BRACKET_DISPATCH_RE.match(first_line))
    )


def _clean_title(raw: Optional[str]) -> Optional[str]:
    if _is_prompt_like(raw):
        return None
    return _clean_label(raw)


def _clean_label(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    text = "".join(ch if ch.isprintable() else " " for ch in raw).strip()
    text = " ".join(text.split())
    if not text:
        return None
    if len(text) > MAX_TITLE_CHARS:
        return text[: MAX_TITLE_CHARS - 1].rstrip() + "…"
    return text


def _codex_home_from_path(path_str: str) -> Optional[Path]:
    parts = Path(path_str).parts
    for marker in ("sessions", "archived_sessions"):
        if marker in parts:
            idx = parts.index(marker)
            if idx > 0:
                return Path(*parts[:idx])
    return None


def _agy_home_from_path(path_str: str) -> Optional[Path]:
    parts = Path(path_str).parts
    if "brain" in parts:
        idx = parts.index("brain")
        if idx > 0:
            return Path(*parts[:idx])
    return None


def _read_codex_home_titles(codex_home: Path) -> Dict[str, str]:
    idx_path = codex_home / "session_index.jsonl"
    try:
        dbs = sorted(codex_home.glob("state_*.sqlite"))
    except OSError:
        dbs = []
    sig_items = []
    for p in [*dbs, idx_path]:
        try:
            st = p.stat()
            sig_items.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    sig = tuple(sig_items)
    key = str(codex_home)
    with _cache_lock:
        hit = _codex_home_cache.get(key)
        if hit is not None and hit[0] == sig:
            return hit[1]

    titles: Dict[str, str] = {}
    from src.core.safe_io.readonly_db import connect_readonly

    for db_path in dbs:
        try:
            conn = connect_readonly(db_path, timeout=0.5)
        except sqlite3.Error:
            continue
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(threads)").fetchall()}
            if "id" not in cols:
                continue
            select_cols = [c for c in ("id", "name", "cwd") if c in cols]
            for row in conn.execute(f"SELECT {', '.join(select_cols)} FROM threads").fetchall():
                rec = dict(zip(select_cols, row))
                tid = rec.get("id")
                if not tid:
                    continue
                cand = _clean_title(rec.get("name"))
                if not cand and rec.get("cwd"):
                    cand = _clean_label(Path(str(rec["cwd"])).name)
                if cand:
                    titles[str(tid)] = cand
        except sqlite3.Error as exc:
            logger.debug("stats_external_codex_sqlite_unreadable", path=str(db_path), error=str(exc))
        finally:
            conn.close()

    if idx_path.is_file():
        try:
            with idx_path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    tid = obj.get("id")
                    tname = _clean_title(obj.get("thread_name"))
                    if tid and tname:
                        titles[str(tid)] = tname
        except OSError as exc:
            logger.debug("stats_external_codex_index_unreadable", path=str(idx_path), error=str(exc))
    with _cache_lock:
        _codex_home_cache[key] = (sig, titles)
    return titles


def _codex_rollout_fallback(path_str: str) -> Optional[str]:
    path = Path(path_str)
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            first = fh.readline(_MAX_SCAN_BYTES)
        if not first:
            return None
        obj = json.loads(first)
        payload = obj.get("payload") if isinstance(obj, dict) else None
        if isinstance(payload, dict) and payload.get("cwd"):
            return _clean_label(Path(str(payload["cwd"])).name)
    except (OSError, ValueError):
        return None
    return None


def _read_agy_home(agy_home: Path) -> Tuple[Dict[str, str], Dict[str, str]]:
    db_path = agy_home / "conversation_summaries.db"
    try:
        st = db_path.stat()
    except OSError:
        return {}, {}
    sig = (st.st_mtime_ns, st.st_size)
    key = str(agy_home)
    with _cache_lock:
        hit = _agy_home_cache.get(key)
        if hit is not None and hit[0] == sig:
            return hit[1], hit[2]

    titles: Dict[str, str] = {}
    parents: Dict[str, str] = {}
    from src.core.safe_io.readonly_db import connect_readonly

    try:
        conn = connect_readonly(db_path, timeout=0.5)
    except sqlite3.Error:
        return titles, parents
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
        if "conversation_id" not in cols:
            return titles, parents
        wanted = [c for c in ("conversation_id", "title", "agent_name", "workspace_uris", "parent_conversation_id") if c in cols]
        for row in conn.execute(f"SELECT {', '.join(wanted)} FROM conversation_summaries").fetchall():
            rec = dict(zip(wanted, row))
            cid = rec.get("conversation_id")
            if not cid:
                continue
            parent = (rec.get("parent_conversation_id") or "").strip()
            if parent:
                parents[str(cid)] = parent
            cand = _clean_title(rec.get("title")) or _clean_title(rec.get("agent_name"))
            if not cand and rec.get("workspace_uris"):
                try:
                    uris = json.loads(rec["workspace_uris"])
                    if isinstance(uris, list) and uris:
                        cand = _clean_label(Path(unquote(urlparse(str(uris[0])).path)).name)
                except ValueError:
                    pass
            if cand:
                titles[str(cid)] = cand
    except sqlite3.Error as exc:
        logger.debug("stats_external_agy_db_unreadable", path=str(db_path), error=str(exc))
    finally:
        conn.close()
    with _cache_lock:
        _agy_home_cache[key] = (sig, titles, parents)
    return titles, parents


def _claude_title_from_file(path_str: str) -> Optional[str]:
    path = Path(path_str)
    if path.parent.name == "subagents":
        root_jsonl = path.parent.parent.with_suffix(".jsonl")
        if root_jsonl.is_file():
            path = root_jsonl
    try:
        st = path.stat()
    except OSError:
        return None
    cache_key = str(path)
    with _cache_lock:
        hit = _claude_file_cache.get(cache_key)
        if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]

    best: Optional[str] = None
    fallback_slug: Optional[str] = None
    fallback_cwd: Optional[str] = None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            scanned_bytes = 0
            for idx, line in enumerate(fh):
                if idx >= _MAX_SCAN_LINES or scanned_bytes >= _MAX_SCAN_BYTES:
                    break
                scanned_bytes += len(line)
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                cand = _clean_title(obj.get("customTitle")) or _clean_title(obj.get("agentName")) or _clean_title(obj.get("summary"))
                if cand:
                    best = cand
                    break
                if not fallback_slug and obj.get("slug"):
                    fallback_slug = _clean_label(obj.get("slug"))
                if not fallback_cwd and obj.get("cwd"):
                    fallback_cwd = _clean_label(Path(str(obj["cwd"])).name)
    except OSError:
        pass

    result = best or fallback_cwd or fallback_slug
    if not result:
        pdir = path.parent
        if pdir.name == "subagents":
            pdir = pdir.parent.parent
        tail = pdir.name.rsplit("-", 1)[-1] if pdir.name else ""
        result = _clean_label(tail)

    with _cache_lock:
        if len(_claude_file_cache) >= _MAX_FILE_CACHE:
            _claude_file_cache.clear()
        _claude_file_cache[cache_key] = (st.st_mtime_ns, st.st_size, result)
    return result


def _cursor_rows(store: StatsStoreLike, *, now: Optional[float] = None) -> List[Tuple[str, str, str]]:
    key = str(store.state_dir)
    clock = time.monotonic() if now is None else now
    with _cache_lock:
        hit = _cursor_cache.get(key)
    try:
        conn = store.connect(readonly=True)
    except (OSError, sqlite3.Error):
        return []
    try:
        top = int(conn.execute("SELECT MAX(rowid) FROM plugin_cursors").fetchone()[0] or 0)
        read_at, seen, rows = hit if hit is not None and clock - hit[0] < CURSOR_CACHE_SECONDS and top >= hit[1] else (clock, 0, [])
        if top > seen:
            rows = rows + [(str(cid), str(path), sys.intern(str(fam))) for cid, path, fam in conn.execute(
                "SELECT conversation_id, path, family FROM plugin_cursors WHERE rowid > ?", (seen,)) if cid and path]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    with _cache_lock:
        _cursor_cache[key] = (read_at, top, rows)
    return rows


def resolve_external_parents(store: StatsStoreLike) -> Dict[str, str]:
    agy_homes: Set[Path] = set()
    for _cid, path, fam in _cursor_rows(store):
        if fam == "agy":
            home = _agy_home_from_path(path)
            if home is not None:
                agy_homes.add(home)
    parents: Dict[str, str] = {}
    for home in agy_homes:
        _titles, pmap = _read_agy_home(home)
        parents.update(pmap)
    return parents


def resolve_external(
    store: StatsStoreLike,
    known: Mapping[str, str],
    parents: Mapping[str, str],
) -> Dict[str, str]:
    cursors = _cursor_rows(store)
    if not cursors:
        return {}

    root_cursors: Dict[str, Tuple[str, str]] = {}
    for cid, path, fam in cursors:
        cur = cid.split(":", 1)[0]
        seen = {cur}
        while cur in parents:
            nxt = parents[cur].split(":", 1)[0]
            if not nxt or nxt in seen:
                break
            seen.add(nxt)
            cur = nxt
        if cur in known:
            continue
        if cur not in root_cursors or cid == cur:
            root_cursors[cur] = (path, fam)

    if not root_cursors:
        return {}

    codex_homes: Dict[Path, Dict[str, str]] = {}
    agy_homes: Dict[Path, Dict[str, str]] = {}
    for path, fam in root_cursors.values():
        if fam == "codex":
            home = _codex_home_from_path(path)
            if home is not None and home not in codex_homes:
                codex_homes[home] = _read_codex_home_titles(home)
        elif fam == "agy":
            home = _agy_home_from_path(path)
            if home is not None and home not in agy_homes:
                agy_homes[home], _ = _read_agy_home(home)

    resolved: Dict[str, str] = {}
    for root, (path, fam) in root_cursors.items():
        if fam == "codex":
            home = _codex_home_from_path(path)
            title = (codex_homes.get(home, {}) if home else {}).get(root) or _codex_rollout_fallback(path)
            if title:
                resolved[root] = f"Codex: {title}"
        elif fam == "agy":
            home = _agy_home_from_path(path)
            title = (agy_homes.get(home, {}) if home else {}).get(root)
            if title:
                resolved[root] = f"Antigravity: {title}"
        elif fam == "claude":
            title = _claude_title_from_file(path)
            if title:
                resolved[root] = f"Claude: {title}"
    return resolved
