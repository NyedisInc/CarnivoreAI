from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import zlib
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

import structlog

from src.core.db import DatastoreUnreadableError, connect, db_path_for
from src.core.hosts.identity import is_remote_root
from src.core.project_store import list_projects
from src.core.stats import agent_names, project_conversations
from src.core.stats.plugin.extract import project_key
from src.core.stats.store_port import StatsStoreLike

logger = structlog.get_logger()

OTHER_GROUP = "@folders"
OTHER_PUBLIC_KEY = "project:other-folders"
CACHE_SECONDS = 30.0

_APP_DB_FOLDERS: Tuple[str, ...] = (
    "SELECT DISTINCT working_dir FROM sessions WHERE working_dir IS NOT NULL AND working_dir != ''",
    "SELECT DISTINCT working_dir FROM conversation_index WHERE working_dir IS NOT NULL AND working_dir != ''",
    "SELECT root FROM project_tombstones",
)


def other_label(count: int) -> str:
    return f"{count} folder outside projects" if count == 1 else f"{count} folders outside projects"


def _safe_name(label: str) -> str:
    if "/" in label or "\\" in label:
        return PurePath(label.replace("\\", "/")).name
    return label


MAX_PARENT_HOPS = 8


@dataclass
class ProjectGroups:

    group: Dict[str, str] = field(default_factory=dict)
    labels: Dict[str, str] = field(default_factory=dict)
    folders: Dict[str, str] = field(default_factory=dict)
    conversations: Dict[str, Optional[str]] = field(default_factory=dict)
    parents: Mapping[str, str] = field(default_factory=dict)
    _placed: Dict[str, Optional[str]] = field(default_factory=dict, repr=False, compare=False)
    _signature: Optional[Tuple[Tuple[int, ...], str]] = field(default=None, repr=False, compare=False)

    def _parent_of(self, conversation_id: str) -> Optional[str]:
        parent = self.parents.get(conversation_id)
        if parent and parent != conversation_id:
            return parent
        base = conversation_id.split(":", 1)[0]
        return base if base != conversation_id else None

    def place(self, conversation_id: Optional[str]) -> Optional[str]:
        if not conversation_id:
            return None
        if conversation_id in self._placed:
            return self._placed[conversation_id]
        found: Optional[str] = None
        seen: set = set()
        current: Optional[str] = conversation_id
        while current and current not in seen and len(seen) < MAX_PARENT_HOPS:
            seen.add(current)
            if current in self.conversations:
                found = self.conversations[current]
                break
            current = self._parent_of(current)
        self._placed[conversation_id] = found
        return found

    def group_of(self, raw: str, conversation_id: Optional[str] = None) -> str:
        folder = self.group.get(raw)
        if folder:
            return folder
        if raw in self.labels:
            return raw
        return self.place(conversation_id) or OTHER_GROUP

    def effective_key(self, raw: str, conversation_id: Optional[str]) -> str:
        if raw in self.group or raw in self.labels:
            return raw
        return self.place(conversation_id) or raw

    def signature(self) -> str:
        identity = (id(self.group), id(self.labels), id(self.folders), id(self.conversations), id(self.parents))
        if self._signature is None or self._signature[0] != identity:
            body = json.dumps([sorted(self.group.items()), sorted(self.labels.items()), sorted(self.folders.items()),
                               sorted(self.conversations.items()), self._parents_digest()], separators=(",", ":"))
            self._signature = (identity, hashlib.sha256(body.encode()).hexdigest()[:24])
        return self._signature[1]

    def _parents_digest(self) -> List[int]:
        total = sum(zlib.crc32(f"{child}\0{parent}".encode()) for child, parent in self.parents.items())
        return [len(self.parents), total % (1 << 32)]

    def folder_of(self, raw: str) -> Optional[str]:
        return self.folders.get(raw)

    def conversation_label(self, raw: str, conversation_id: Optional[str] = None,
                           allowed: Optional[FrozenSet[str]] = None) -> str:
        group = self.group_of(raw, conversation_id)
        by_session = raw not in self.group and raw not in self.labels
        if allowed is not None and by_session and group != OTHER_GROUP and group not in allowed:
            group = OTHER_GROUP
        if group != OTHER_GROUP:
            return self.labels[group]
        return self.folders.get(raw) or other_label(1)

    def other_detail(self, members: Iterable[str]) -> Dict[str, object]:
        keys = list(dict.fromkeys(members))
        names: List[str] = []
        for raw in keys:
            name = self.folders.get(raw)
            if name and name not in names:
                names.append(name)
        unnamed = sum(1 for raw in keys if raw not in self.folders)
        return {"count": len(keys), "folders": names, "unnamed": unnamed}


def _registered(app_db: sqlite3.Connection) -> List[Tuple[str, str, List[str], int]]:
    found: List[Tuple[str, str, List[str], int]] = []
    for row in list_projects(app_db, include_archived=True):
        label = _safe_name((row["display_name"] or "").strip())
        root = row["root"]
        if not label or not root or is_remote_root(root):
            continue
        spellings = [p for p in (row["root"], row["raw_path"]) if p and not is_remote_root(p)]
        found.append((os.path.realpath(os.path.expanduser(root)), label, spellings, row["id"]))
    found.sort(key=lambda item: len(item[0]), reverse=True)
    return found


TRANSCRIPT_PROBE_BYTES = 65536
_dir_cwd: Dict[str, Optional[str]] = {}


def _first_cwd(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as handle:
            head = handle.read(TRANSCRIPT_PROBE_BYTES)
    except OSError as exc:
        logger.debug("stats_project_transcript_unreadable", error=str(exc))
        return None
    for line in head.split(b"\n"):
        if b'"cwd"' not in line:
            continue
        try:
            value = json.loads(line).get("cwd")
        except (ValueError, AttributeError):
            continue
        if isinstance(value, str) and value:
            return value
    return None


def _transcript_folders(app_db: sqlite3.Connection) -> List[str]:
    rows = app_db.execute(
        "SELECT path FROM transcript_files WHERE family = 'claude' AND kind = 'conversation' "
        "AND status != 'gone' AND dataless = 0").fetchall()
    newest: Dict[str, str] = {}
    for (path,) in rows:
        newest.setdefault(os.path.dirname(path), path)
    for folder, path in newest.items():
        if folder not in _dir_cwd:
            _dir_cwd[folder] = _first_cwd(path)
    return [cwd for folder, cwd in _dir_cwd.items() if cwd and folder in newest]


def known_folders(app_db: Optional[sqlite3.Connection]) -> List[str]:
    paths: List[str] = []
    if app_db is not None:
        try:
            paths.extend(_transcript_folders(app_db))
        except sqlite3.Error as exc:
            logger.debug("stats_project_transcripts_unreadable", error=str(exc))
        for sql in _APP_DB_FOLDERS:
            try:
                paths.extend(row[0] for row in app_db.execute(sql))
            except sqlite3.Error as exc:
                logger.debug("stats_project_folders_unreadable", sql=sql[:40], error=str(exc))
    return [p for p in paths if isinstance(p, str) and p and not is_remote_root(p)]


def _conversation_map(app_db: Optional[sqlite3.Connection],
                      registered: List[Tuple[str, str, List[str], int]]) -> Dict[str, str]:
    if app_db is None:
        return {}
    by_project_id = {project_id: project_key(root) for root, _label, _spellings, project_id in registered}
    return project_conversations.conversation_groups(app_db, by_project_id)


def resolve(store: StatsStoreLike) -> ProjectGroups:
    groups = ProjectGroups()
    try:
        app_db = connect(db_path_for(store.state_dir), create=False)
    except DatastoreUnreadableError as exc:
        logger.warning("stats_project_groups_app_db_unreadable", error=str(exc))
        app_db = None
    try:
        registered = _registered(app_db) if app_db is not None else []
        folders = known_folders(app_db)
        groups.conversations = _conversation_map(app_db, registered)
    except sqlite3.Error as exc:
        logger.warning("stats_project_groups_failed", error=str(exc))
        registered, folders = [], []
    finally:
        if app_db is not None:
            app_db.close()
    if groups.conversations:
        groups.parents = agent_names.parent_map_for(store)
    for root, label, spellings, _project_id in registered:
        group = project_key(root)
        groups.labels.setdefault(group, label)
        for path in spellings:
            groups.group.setdefault(project_key(path), group)
    for path in folders:
        real = os.path.realpath(os.path.expanduser(path))
        raw = project_key(real)
        groups.folders.setdefault(raw, PurePath(real).name or real)
        if raw in groups.group:
            continue
        for root, _label, _spellings, _project_id in registered:
            if real == root or real.startswith(root.rstrip("/") + "/"):
                groups.group[raw] = project_key(root)
                break
    return groups


def keys_placed_by_conversation(stats_db: sqlite3.Connection, groups: ProjectGroups,
                                keys: Iterable[str]) -> Dict[str, str]:
    wanted = {k for k in keys if k not in groups.group and k not in groups.labels}
    if not wanted:
        return {}
    answers: Dict[str, Optional[str]] = {}
    for key, conversation in stats_db.execute(
            "SELECT DISTINCT p.name, s.conversation_id FROM usage_hour u JOIN dim_project p ON p.id = u.project "
            "JOIN dim_source s ON s.id = u.src"):
        if key not in wanted:
            continue
        group = groups.place(conversation)
        answers[key] = group if answers.get(key, group) == group else None
    return {key: group for key, group in answers.items() if group}


_cache_lock = threading.Lock()
_cache: Dict[str, Tuple[float, ProjectGroups]] = {}


def groups_for(store: StatsStoreLike, *, now: Optional[float] = None) -> ProjectGroups:
    clock = time.monotonic() if now is None else now
    key = str(store.state_dir)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and clock - hit[0] < CACHE_SECONDS:
            return hit[1]
    fresh = resolve(store)
    with _cache_lock:
        _cache[key] = (clock, fresh)
    return fresh


def forget() -> None:
    with _cache_lock:
        _cache.clear()
