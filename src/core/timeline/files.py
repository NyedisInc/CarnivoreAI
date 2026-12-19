
from __future__ import annotations

import os
import stat as stat_module
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.core.subagents.reader import subagents_dir_for
from src.core.timeline.model import FILE_KEY_MAIN, THREAD_AGENT_PREFIX, THREAD_RE


class UnknownThreadError(ValueError):
    pass


SUBAGENT_PREFIX = "agent-"
SUFFIX = ".jsonl"
WORKFLOWS_DIR = "workflows"
WORKFLOW_PREFIX = "wf_"
MAX_WORKFLOW_FOLDERS = 256
LISTING_CACHE_FOLDERS = 256

_LISTING_CACHE: "OrderedDict[str, Tuple[tuple, Dict[str, str]]]" = OrderedDict()
_LISTING_LOCK = threading.Lock()


class AgentListing(Dict[str, str]):

    key: Optional[tuple] = None


def _agent_entries(real_folder: str) -> List[os.DirEntry]:
    with os.scandir(real_folder) as scan:
        found = [e for e in scan if e.name.startswith(SUBAGENT_PREFIX) and e.name.endswith(SUFFIX)]
    found.sort(key=lambda e: e.name)
    return found


def _mtime(path: str) -> Optional[int]:
    try:
        return os.stat(path, follow_symlinks=False).st_mtime_ns
    except OSError:
        return None


def _workflow_folders(real_folder: str) -> List[str]:
    root = os.path.join(real_folder, WORKFLOWS_DIR)
    try:
        if not stat_module.S_ISDIR(os.lstat(root).st_mode):
            return []
        with os.scandir(root) as scan:
            runs = [e.path for e in scan if e.name.startswith(WORKFLOW_PREFIX) and e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    return sorted(runs)[:MAX_WORKFLOW_FOLDERS]


def _stamp(real_folder: str, stat: os.stat_result, runs: List[str]) -> tuple:
    return (stat.st_mtime_ns, stat.st_ino, _mtime(os.path.join(real_folder, WORKFLOWS_DIR)), tuple((run, _mtime(run)) for run in runs))


def _list_folder(real_folder: str, runs: List[str]) -> Dict[str, str]:
    listing: Dict[str, str] = {}
    for folder in [real_folder, *runs]:
        try:
            entries = _agent_entries(folder)
        except OSError:
            if folder == real_folder:
                raise
            continue
        for e in entries:
            if folder != real_folder and e.is_symlink():
                continue
            listing.setdefault(e.name[len(SUBAGENT_PREFIX):-len(SUFFIX)], os.path.realpath(e.path) if e.is_symlink() else os.path.join(folder, e.name))
    return listing


def main_file(conv: str, working_dir: Optional[str]) -> str:
    from src.core.bookmarks import locate  # noqa: PLC0415

    return os.path.realpath(locate.find_transcript(conv, working_dir))


def agent_files(main_real: str) -> AgentListing:
    real_folder = os.path.realpath(subagents_dir_for(Path(main_real)))
    try:
        stat = os.stat(real_folder)
    except OSError:
        return AgentListing()
    with _LISTING_LOCK:
        cached = _LISTING_CACHE.get(real_folder)
    if cached is not None:
        if cached[0] == _stamp(real_folder, stat, [run for run, _mtime in cached[0][3]]):
            with _LISTING_LOCK:
                if real_folder in _LISTING_CACHE:
                    _LISTING_CACHE.move_to_end(real_folder)
            return _copy(cached[1], (real_folder, cached[0]))
    runs = _workflow_folders(real_folder)
    stamp = _stamp(real_folder, stat, runs)
    try:
        listing = _list_folder(real_folder, runs)
    except OSError:
        return AgentListing()
    with _LISTING_LOCK:
        _LISTING_CACHE[real_folder] = (stamp, listing)
        _LISTING_CACHE.move_to_end(real_folder)
        while len(_LISTING_CACHE) > LISTING_CACHE_FOLDERS:
            _LISTING_CACHE.popitem(last=False)
    return _copy(listing, (real_folder, stamp))


def _copy(listing: Dict[str, str], key: tuple) -> AgentListing:
    out = AgentListing(listing)
    out.key = key
    return out


def file_for_thread(main_real: str, thread: Optional[str]) -> Optional[tuple]:
    if thread is None:
        return FILE_KEY_MAIN, main_real
    if not THREAD_RE.match(thread):
        raise UnknownThreadError("a thread is main, side, agent:<id> or wf:<id>")
    if not thread.startswith(THREAD_AGENT_PREFIX):
        return FILE_KEY_MAIN, main_real
    agent_id = thread[len(THREAD_AGENT_PREFIX):]
    found = agent_files(main_real).get(agent_id)
    return (agent_id, found) if found else None


def locate_or_none(conv: str, working_dir: Optional[str]) -> Optional[str]:
    from src.core.bookmarks.errors import TranscriptUnavailable  # noqa: PLC0415

    try:
        return main_file(conv, working_dir)
    except TranscriptUnavailable:
        return None
