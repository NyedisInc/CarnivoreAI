from __future__ import annotations

import sqlite3
import threading
import time
from typing import Dict, Mapping, Optional, Tuple

import structlog

from src.core.db import DatastoreUnreadableError, connect, db_path_for
from src.core.product_identity import strip_session_prefix
from src.core.stats import external_agent_names
from src.core.stats.store_port import StatsStoreLike

logger = structlog.get_logger()

CACHE_SECONDS = 30.0
UNNAMED = "unnamed agent"

_lock = threading.Lock()
_cache: Dict[str, Tuple[float, Dict[str, str]]] = {}
_parent_cache: Dict[str, Tuple[float, Dict[str, str]]] = {}


def root_of(conversation_id: str, parents: Optional[Mapping[str, str]] = None) -> str:
    cur = conversation_id.split(":", 1)[0]
    if not parents:
        return cur
    seen = {cur}
    while cur in parents:
        nxt = parents[cur].split(":", 1)[0]
        if not nxt or nxt in seen:
            break
        seen.add(nxt)
        cur = nxt
    return cur


def resolve_parents(store: StatsStoreLike) -> Dict[str, str]:
    parents = external_agent_names.resolve_external_parents(store)
    try:
        conn = store.connect(readonly=True)
    except (OSError, sqlite3.Error) as exc:
        logger.debug("stats_parent_map_unreadable", error=str(exc))
        return parents
    try:
        rows = conn.execute(
            "SELECT conversation_id, parent_conversation_id FROM dim_source "
            "WHERE parent_conversation_id IS NOT NULL AND parent_conversation_id != ''"
        ).fetchall()
    except sqlite3.Error as exc:
        logger.debug("stats_parent_map_failed", error=str(exc))
        return parents
    finally:
        conn.close()
    for cid, parent in rows:
        if cid and parent:
            parents[cid.split(":", 1)[0]] = parent.split(":", 1)[0]
    return parents


def parent_map_for(store: StatsStoreLike, *, now: Optional[float] = None) -> Dict[str, str]:
    clock = time.monotonic() if now is None else now
    key = str(store.state_dir)
    with _lock:
        hit = _parent_cache.get(key)
        if hit is not None and clock - hit[0] < CACHE_SECONDS:
            return hit[1]
    fresh = resolve_parents(store)
    with _lock:
        _parent_cache[key] = (clock, fresh)
    return fresh


def _name_of(title: Optional[str], tmux_name: Optional[str]) -> Optional[str]:
    if title and title.strip():
        return title.strip()
    if tmux_name:
        return strip_session_prefix(tmux_name) or tmux_name
    return None


def _peer_names(app_db: sqlite3.Connection) -> Dict[str, str]:
    try:
        rows = app_db.execute("SELECT conversation_id, agent_name FROM pack_rollups WHERE agent_name IS NOT NULL "
                              "ORDER BY hour").fetchall()
    except sqlite3.Error as exc:
        logger.info("stats_agent_names_peer_unreadable", error=str(exc))
        return {}
    return {root_of(cid): name for cid, name in rows}


def local_names(store: StatsStoreLike) -> Dict[str, str]:
    return resolve(store, peers=False)


def _historical_session_names(app_db: sqlite3.Connection) -> Dict[str, str]:
    names: Dict[str, str] = {}
    try:
        for cid, session_name in app_db.execute(
            "SELECT conversation_id, session_name FROM conversation_index "
            "WHERE conversation_id IS NOT NULL AND conversation_id != '' "
            "AND session_name IS NOT NULL AND session_name != ''"
        ).fetchall():
            cleaned = session_name.strip()
            if cleaned:
                names[cid] = cleaned
    except sqlite3.Error:
        pass
    try:
        for cid, title, tmux_name in app_db.execute(
            "SELECT sc.conversation_id, s.title, s.tmux_name "
            "FROM session_conversations sc JOIN sessions s ON s.session_uuid = sc.session_uuid "
            "WHERE sc.conversation_id IS NOT NULL AND sc.conversation_id != '' ORDER BY sc.id"
        ).fetchall():
            name = _name_of(title, tmux_name)
            if name:
                names[cid] = name
    except sqlite3.Error:
        pass
    return names


def resolve(store: StatsStoreLike, *, peers: bool = True) -> Dict[str, str]:
    names: Dict[str, str] = {}
    local_sessions: Dict[str, str] = {}
    try:
        app_db = connect(db_path_for(store.state_dir), create=False)
    except DatastoreUnreadableError as exc:
        logger.warning("stats_agent_names_app_db_unreadable", error=str(exc))
        app_db = None
    if app_db is not None:
        try:
            if peers:
                names.update(_peer_names(app_db))
            local_sessions.update(_historical_session_names(app_db))
            rows = app_db.execute(
                "SELECT claude_session_uuid, title, tmux_name FROM sessions "
                "WHERE claude_session_uuid IS NOT NULL AND claude_session_uuid != '' ORDER BY id").fetchall()
            for uuid, title, tmux_name in rows:
                name = _name_of(title, tmux_name)
                if name:
                    local_sessions[uuid] = name
        except sqlite3.Error as exc:
            logger.warning("stats_agent_names_failed", error=str(exc))
        finally:
            app_db.close()

    parents = parent_map_for(store)
    names.update(external_agent_names.resolve_external(store, local_sessions, parents))
    names.update(local_sessions)
    return names


def names_for(store: StatsStoreLike, *, now: Optional[float] = None) -> Dict[str, str]:
    clock = time.monotonic() if now is None else now
    key = str(store.state_dir)
    with _lock:
        hit = _cache.get(key)
        if hit is not None and clock - hit[0] < CACHE_SECONDS:
            return hit[1]
    fresh = resolve(store)
    with _lock:
        _cache[key] = (clock, fresh)
    return fresh


def forget() -> None:
    with _lock:
        _cache.clear()
        _parent_cache.clear()
    external_agent_names.forget()
