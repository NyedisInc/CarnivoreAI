
from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

import structlog

logger = structlog.get_logger()

RESCAN_SECONDS: float = 60.0

DEBOUNCE_MS: int = 150
STEP_MS: int = 100

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_FILE_RE = re.compile(r"(?:^|-)(%s)\.jsonl$" % _UUID, re.IGNORECASE)

Entry = Tuple[str, int, float]
Key = Tuple[str, str]

CLAUDE = "claude"
CODEX = "codex"

RESYNC = "*"

ARM_SETTLE_SECONDS: float = 0.3

RACY_WINDOW_NS: int = 1_000_000_000

ARM_WAIT_SECONDS: float = 1.0

_Listing = Tuple[Tuple[int, int, int], Tuple[str, ...], Tuple[Tuple[Key, str], ...], bool]


def key_of(path: str) -> Optional[Key]:
    name = os.path.basename(path)
    uuid = uuid_of(name)
    if uuid is None:
        return None
    return (CODEX if name.startswith("rollout-") else CLAUDE, uuid)


def uuid_of(path: str) -> Optional[str]:
    match = _FILE_RE.search(os.path.basename(path))
    return match.group(1).lower() if match else None


class FsEventIndex:

    def __init__(
        self, roots: Iterable[str], *, rescan_seconds: float = RESCAN_SECONDS,
        roots_source: Optional[Callable[[], Iterable[str]]] = None,
    ) -> None:
        self.roots = tuple(os.path.abspath(str(r)) for r in roots)
        self._roots_source = roots_source
        self._rescan_seconds = rescan_seconds
        self._entries: Dict[Key, Entry] = {}
        self._paths: Dict[Key, Set[str]] = {}
        self._blind: Set[str] = set()
        self._walked: Tuple[Dict[Key, Set[str]], Set[str]] = ({}, set())
        self._aliases: Tuple[Tuple[str, str], ...] = ()
        self._doubt = 0
        self._proven = -1
        self._rescan_now = asyncio.Event()
        self._lock = threading.Lock()
        self._touched: Optional[Set[Tuple[Key, str]]] = None
        self._absorber = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fs-event-index")
        self._absorbing = False
        self._subscribers: Dict[int, Callable[[Set[str]], None]] = {}
        self._next_token = 0
        self.ready = False
        self.watching = False
        self._watched: Tuple[str, ...] = ()
        self._target: Tuple[str, ...] = ()
        self._stop = asyncio.Event()
        self._rewatch = asyncio.Event()
        self._listings: Dict[str, _Listing] = {}


    @staticmethod
    def _under(path: str, roots: Iterable[str]) -> bool:
        p = os.path.abspath(path)
        return any(p == r or p.startswith(r + os.sep) for r in roots)

    def covers(self, path: str) -> bool:
        return self._under(path, self.roots)

    def serves(self, path: str) -> bool:
        return self.watching and self._under(path, self._watched)

    def lookup(self, uuid: str, kind: str = CODEX) -> Optional[str]:
        entry = self.entry(uuid, kind)
        return entry[0] if entry else None

    def entry(self, uuid: str, kind: str = CODEX) -> Optional[Entry]:
        with self._lock:
            return self._entries.get((kind, str(uuid).lower()))

    def paths(self, uuid: str, kind: str = CODEX) -> Tuple[str, ...]:
        key = (kind, str(uuid).lower())
        with self._lock:
            held = self._paths.get(key)
            if held:
                return tuple(held)
            entry = self._entries.get(key)
        return (entry[0],) if entry else ()

    def complete(self, root: str) -> bool:
        base = os.path.abspath(str(root))
        if self._absorbing or not (self.ready and self.watching and self._proven == self._doubt):
            return False
        if base not in self._watched or base not in self.roots:
            return False
        return not any(d == base or d.startswith(base + os.sep) for d in tuple(self._blind))

    def distrust(self) -> None:
        self._doubt += 1

    def subscribe(self, callback: Callable[[Set[str]], None]) -> Callable[[], None]:
        token = self._next_token
        self._next_token += 1
        self._subscribers[token] = callback
        return lambda: self._subscribers.pop(token, None) and None


    def _apply(self, path: str) -> None:
        key = key_of(path)
        if key is None:
            return
        if self._aliases and not self._under(path, self.roots):
            for real, root in self._aliases:
                if path.startswith(real + os.sep):
                    path = root + path[len(real):]
                    break
        try:
            st = os.stat(path)
        except OSError:
            with self._lock:
                if self._touched is not None:
                    self._touched.add((key, path))
                held = self._paths.get(key)
                if held is not None:
                    held.discard(path)
                if self._entries.get(key, ("",))[0] == path:
                    del self._entries[key]
            return
        with self._lock:
            if self._touched is not None:
                self._touched.add((key, path))
            self._paths.setdefault(key, set()).add(path)
            prior = self._entries.get(key)
            if prior is None or path >= prior[0]:
                self._entries[key] = (path, st.st_size, st.st_mtime)

    def _scan(self) -> None:
        seen: Dict[Key, Entry] = {}
        with self._lock:
            known = dict(self._entries)
            self._touched = set()
        doubt, self._proven = self._doubt, -1
        self._walked = ({}, set())
        done = False
        try:
            self._aliases = tuple(
                (real, root) for root in self.roots for real in (os.path.realpath(root),) if real != root
            )
            self._walk(seen, known)
            filed = list(self.roots)
            for real, root in self._aliases:
                if self._under(real, filed):
                    self._walked[1].add(root)
                filed.append(real)
            done = True
        finally:
            copies, blind = self._walked
            with self._lock:
                touched, self._touched = self._touched or set(), None
                for key, path in touched:
                    if key in self._entries:
                        seen[key] = self._entries[key]
                    else:
                        seen.pop(key, None)
                    held = copies.setdefault(key, set())
                    if path in self._paths.get(key, ()):
                        held.add(path)
                    else:
                        held.discard(path)
                self._entries, self._paths, self._blind = seen, copies, blind
                if done:
                    self._proven = doubt

    def _walk(self, seen: Dict[Key, Entry], known: Dict[Key, Entry]) -> None:
        copies, blind = self._walked
        previous, self._listings = self._listings, {}
        stack = [r for r in self.roots if os.path.isdir(r)]
        while stack:
            directory = stack.pop()
            listing, readable = self._listing_of(directory, previous.get(directory))
            if not readable:
                if os.path.lexists(directory):
                    blind.add(directory)
                for key, prior in known.items():
                    if os.path.dirname(prior[0]) == directory:
                        seen.setdefault(key, prior)
            if listing is None:
                continue
            stack.extend(listing[1])
            if listing[3] and directory in self.roots:
                blind.add(directory)
            for key, path in listing[2]:
                try:
                    st = os.stat(path)
                except FileNotFoundError:
                    continue
                except OSError:
                    blind.add(directory)
                    continue
                copies.setdefault(key, set()).add(path)
                prior = seen.get(key)
                if prior is None or path >= prior[0]:
                    seen[key] = (path, st.st_size, st.st_mtime)

    def _listing_of(self, directory: str, previous: Optional[_Listing]) -> Tuple[Optional[_Listing], bool]:
        try:
            stat = os.stat(directory)
        except OSError:
            return None, False
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns)
        if previous is not None and previous[0] == signature:
            self._listings[directory] = previous
            return previous, True
        subdirs: List[str] = []
        files: List[Tuple[Key, str]] = []
        complete = True
        readable = True
        links = False
        try:
            with os.scandir(directory) as it:
                for item in it:
                    try:
                        if item.is_dir(follow_symlinks=False):
                            subdirs.append(item.path)
                            continue
                        if item.is_symlink() and item.is_dir():
                            links = True
                    except OSError:
                        complete = False
                        continue
                    key = key_of(item.name)
                    if key is not None:
                        files.append((key, item.path))
        except OSError:
            complete = readable = False
        listing: _Listing = (signature, tuple(subdirs), tuple(files), links)
        if complete and time.time_ns() - stat.st_mtime_ns > RACY_WINDOW_NS:
            self._listings[directory] = listing
        return listing, readable

    def _absorb(self, folder: str) -> None:
        if os.path.islink(folder):
            self.distrust()
            return
        stack = [folder]
        while stack:
            listing, readable = self._listing_of(stack.pop(), None)
            if not readable or (listing is not None and listing[3]):
                self.distrust()
            if listing is None:
                continue
            stack.extend(listing[1])
            for _key, path in listing[2]:
                self._apply(path)

    def _notify(self, paths: Set[str]) -> None:
        for callback in list(self._subscribers.values()):
            try:
                callback(paths)
            except Exception as exc:  # noqa: BLE001
                logger.warning("fs_event_index_subscriber_failed", error=str(exc))

    def _present_roots(self) -> Tuple[str, ...]:
        return tuple(r for r in self.roots if os.path.isdir(r))

    async def _wait_rescan(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._rescan_now.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        self._rescan_now.clear()

    async def _rescan_loop(self) -> None:
        await self._wait_rescan(ARM_WAIT_SECONDS)
        while not self._stop.is_set():
            try:
                if self._roots_source is not None:
                    found = await asyncio.to_thread(self._roots_source)
                    self.roots = tuple(os.path.abspath(str(r)) for r in found)
                await asyncio.to_thread(self._scan)
                first = not self.ready
                self.ready = True
                if first:
                    logger.info("fs_event_index_scanned", entries=len(self._entries), roots=list(self._present_roots()))
            except Exception as exc:  # noqa: BLE001
                logger.warning("fs_event_index_scan_failed", error=str(exc))
            if self._present_roots() != self._target:
                self._rewatch.set()
            if not self._stop.is_set():
                await self._wait_rescan(self._rescan_seconds)

    async def _wait_stop_or_rewatch(self) -> None:
        waits = [asyncio.ensure_future(self._stop.wait()), asyncio.ensure_future(self._rewatch.wait())]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waits:
                w.cancel()

    async def _watch_once(self, roots: Tuple[str, ...]) -> None:
        from watchfiles import Change, awatch

        done = asyncio.Event()

        async def either() -> None:
            await self._wait_stop_or_rewatch()
            done.set()

        guard = asyncio.ensure_future(either())
        stream = awatch(*roots, stop_event=done, debounce=DEBOUNCE_MS, step=STEP_MS, ignore_permission_denied=True).__aiter__()
        pending = asyncio.ensure_future(stream.__anext__())
        try:
            await asyncio.sleep(ARM_SETTLE_SECONDS)
            refused = pending.exception() if pending.done() else None
            if refused is not None and not isinstance(refused, StopAsyncIteration):
                raise refused
            self._watched, self.watching = roots, True
            self.distrust()
            self._rescan_now.set()
            logger.info(
                "fs_event_index_watching", roots=list(roots),
                missing=[r for r in self.roots if r not in roots], rescan_seconds=self._rescan_seconds,
            )
            self._notify({RESYNC})
            while True:
                try:
                    changes = await pending
                except StopAsyncIteration:
                    return
                pending = asyncio.ensure_future(stream.__anext__())
                paths = {p for _kind, p in changes}
                folders = [p for kind, p in changes if kind == Change.added and key_of(p) is None and os.path.isdir(p)]
                self._absorbing = bool(folders)
                for path in paths:
                    self._apply(path)
                self._notify(paths)
                for folder in folders:
                    await asyncio.get_running_loop().run_in_executor(self._absorber, self._absorb, folder)
                self._absorbing = False
        finally:
            self.watching = self._absorbing = False
            self.distrust()
            pending.cancel()
            guard.cancel()
            self._notify({RESYNC})

    async def _watch_loop(self) -> None:
        try:
            import watchfiles  # noqa: F401
        except ImportError:
            logger.info("fs_event_index_unavailable", reason="no_watchfiles")
            return
        while not self._stop.is_set():
            self._rewatch.clear()
            roots = self._target = self._present_roots()
            try:
                if roots:
                    await self._watch_once(roots)
                else:
                    logger.info("fs_event_index_waiting_for_roots", roots=list(self.roots))
                    await self._wait_stop_or_rewatch()
                    continue
            except Exception as exc:  # noqa: BLE001
                logger.warning("fs_event_index_watch_failed", error=str(exc))
            if not self._stop.is_set() and not self._rewatch.is_set():
                await asyncio.sleep(min(self._rescan_seconds, 5.0))

    async def run(self) -> None:
        try:
            await asyncio.gather(self._rescan_loop(), self._watch_loop())
        finally:
            self._absorber.shutdown(wait=False)

    def stop(self) -> None:
        self._stop.set()
        self._rescan_now.set()


_index: Optional[FsEventIndex] = None
_task: Optional["asyncio.Task[None]"] = None


def default_roots() -> Tuple[str, ...]:
    from src.core.attention.codex_gather import DEFAULT_CODEX_HOME

    roots: List[str] = [
        str(Path.home() / ".claude" / "projects"),
        os.path.join(os.path.expanduser(DEFAULT_CODEX_HOME), "sessions"),
    ]
    accounts_dir = Path.home() / ".carnivore" / "accounts"
    try:
        if accounts_dir.is_dir():
            for child in sorted(accounts_dir.iterdir()):
                if not child.is_dir():
                    continue
                claude_proj = child / "projects"
                if claude_proj.is_dir():
                    roots.append(str(claude_proj))
                codex_sess = child / "sessions"
                if codex_sess.is_dir():
                    roots.append(str(codex_sess))
    except OSError:
        pass
    seen: set[str] = set()
    unique: List[str] = []
    for root in roots:
        if root not in seen:
            seen.add(root)
            unique.append(root)
    return tuple(unique)


def start() -> FsEventIndex:
    global _index, _task
    loop = asyncio.get_running_loop()
    if _index is None or _task is None or _task.done() or _task.get_loop() is not loop:
        _index = FsEventIndex(default_roots(), rescan_seconds=RESCAN_SECONDS, roots_source=default_roots)
        _task = loop.create_task(_index.run(), name="fs-event-index")
    return _index


def current() -> Optional[FsEventIndex]:
    return _index
