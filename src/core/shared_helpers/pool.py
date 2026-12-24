
from __future__ import annotations

import asyncio
import json
import math
import os
import time
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable, Dict, List, Mapping, Optional, Tuple

import structlog

from src.core.mcp.protocol import METHOD_NOT_FOUND, _error
from src.core.shared_helpers.process import NOT_SUPPORTED, HelperError, HelperProcess

logger = structlog.get_logger()

IDLE_S = 600.0
SPARE_IDLE_S = 60.0
SPARE_AFTER_S = 1.0
MAX_COPIES = 3
MAX_OPEN_CALLS = 32
BACKOFF_FIRST_S = 1.0
BACKOFF_MAX_S = 60.0
BACKOFF_WAIT_S = 2.0

FORWARDED = frozenset({"tools/call", "tools/list", "prompts/get", "prompts/list", "resources/read", "resources/list",
                       "resources/templates/list", "completion/complete"})


@dataclass
class _Group:

    copies: List[HelperProcess] = field(default_factory=list)
    failures: int = 0
    retry_at: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    freed: asyncio.Event = field(default_factory=asyncio.Event)
    timers: Dict[HelperProcess, asyncio.TimerHandle] = field(default_factory=dict)


def _fingerprint(entry: Mapping[str, Any]) -> Tuple[Any, ...]:
    stamps = []
    for word in (entry["command"], *(entry.get("args") or [])):
        try:
            stamps.append(os.stat(word).st_mtime_ns if os.path.isabs(word) else 0)
        except OSError:
            stamps.append(0)
    return (json.dumps(entry, sort_keys=True), *stamps)


class SharedHelpers:

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._groups: Dict[str, _Group] = {}
        self._stops: set["asyncio.Task[None]"] = set()

    def _copies(self, name: str) -> List[HelperProcess]:
        group = self._groups.get(name)
        return [c for c in group.copies if not c.closed] if group else []

    async def connect(self, name: str, entry: Mapping[str, Any]) -> dict:
        group = self._groups.setdefault(name, _Group())
        fresh = await asyncio.to_thread(_fingerprint, entry)
        async with group.lock:
            for old in self._copies(name):
                if old.made_from != fresh and not old.calls:
                    group.copies.remove(old)
                    await old.stop()
            copy = next(iter(self._copies(name)), None) or await self._start(name, group, entry)
            return copy.initialize_result()

    async def request(self, name: str, entry: Mapping[str, Any], owner: str,
                      message: Mapping[str, Any]) -> AsyncGenerator[Optional[dict], None]:
        group = self._groups.setdefault(name, _Group())
        method, caller_id = message.get("method"), message.get("id")
        if method not in FORWARDED:
            yield _error(caller_id, METHOD_NOT_FOUND, NOT_SUPPORTED)
            return
        params = message.get("params")
        known = next((c.lists[method] for c in self._copies(name) if method in c.lists), None)
        if known is not None and not (isinstance(params, dict) and params.get("cursor")):
            yield {"jsonrpc": "2.0", "id": caller_id, "result": known}
            return
        copy = await self._copy_for_call(name, group, entry)
        if timer := group.timers.pop(copy, None):
            timer.cancel()
        async with aclosing(copy.call(owner, message)) as answers:
            async for answer in answers:
                if answer is not None and "result" in answer:
                    group.failures = 0
                yield answer

    async def _copy_for_call(self, name: str, group: _Group, entry: Mapping[str, Any]) -> HelperProcess:
        copies = self._copies(name)
        if copies and all(c.calls for c in copies) and (len(copies) < MAX_COPIES or any(c.abandoned() for c in copies)):
            group.freed.clear()
            try:
                await asyncio.wait_for(group.freed.wait(), SPARE_AFTER_S)
            except TimeoutError:
                pass
        async with group.lock:
            copies = self._copies(name)
            if len(copies) >= MAX_COPIES and all(c.calls for c in copies):
                if left := next((c for c in copies if c.abandoned()), None):
                    self._drop(group, left)
                    copies.remove(left)
            if sum(len(c.calls) for c in copies) >= MAX_OPEN_CALLS:
                raise HelperError(f"the shared {name} helper has too many calls open; try again in a moment")
            free = next((c for c in copies if not c.calls), None)
            if free is None and len(copies) < MAX_COPIES:
                free = await self._start(name, group, entry)
            return free or min(copies, key=lambda c: len(c.calls))

    async def _start(self, name: str, group: _Group, entry: Mapping[str, Any]) -> HelperProcess:
        wait = group.retry_at - self._clock()
        if wait > BACKOFF_WAIT_S:
            raise HelperError(f"the shared {name} helper keeps stopping; it can be started again in {math.ceil(wait)} seconds")
        if wait > 0:
            await asyncio.sleep(wait)
        copy = HelperProcess(name, entry, await asyncio.to_thread(_fingerprint, entry),
                             on_free=lambda free: self._freed(group, free), on_stuck=lambda hung: self._drop(group, hung),
                             on_exit=lambda gone: self._ended(group, gone))
        try:
            await copy.start()
        except HelperError:
            self._failed(name, group)
            raise
        group.copies.append(copy)
        logger.info("shared_helper_started", helper=name, copies=len(group.copies))
        self._freed(group, copy)
        return copy

    def _failed(self, name: str, group: _Group) -> None:
        group.failures += 1
        wait = min(BACKOFF_MAX_S, BACKOFF_FIRST_S * 2 ** (group.failures - 1))
        group.retry_at = self._clock() + wait
        logger.warning("shared_helper_failed", helper=name, failures=group.failures, retry_in_s=wait)

    def _ended(self, group: _Group, copy: HelperProcess) -> None:
        if timer := group.timers.pop(copy, None):
            timer.cancel()
        if copy in group.copies:
            group.copies.remove(copy)
            if not copy.stopping:
                self._failed(copy.name, group)

    def _freed(self, group: _Group, copy: HelperProcess) -> None:
        if copy not in group.copies:
            return
        group.freed.set()
        if timer := group.timers.pop(copy, None):
            timer.cancel()
        quiet = IDLE_S if group.copies[:1] == [copy] else SPARE_IDLE_S
        group.timers[copy] = asyncio.get_running_loop().call_later(quiet, self._stop_now, group, copy)

    def _stop_now(self, group: _Group, copy: HelperProcess) -> None:
        group.timers.pop(copy, None)
        if not copy.calls:
            self._drop(group, copy)

    def _drop(self, group: _Group, copy: HelperProcess) -> None:
        if copy not in group.copies:
            return
        group.copies.remove(copy)
        task = asyncio.get_running_loop().create_task(copy.stop(), name=f"shared-helper-stop-{copy.name}")
        self._stops.add(task)
        task.add_done_callback(self._stops.discard)

    def cancel(self, name: str, owner: str, caller_id: Any, reason: Any = None) -> bool:
        return any(copy.cancel(owner, caller_id, reason) for copy in self._copies(name))

    def end_calls(self) -> int:
        return sum(copy.end_calls() for group in self._groups.values() for copy in group.copies)

    async def stop_all(self) -> None:
        copies = [copy for group in self._groups.values() for copy in group.copies]
        for group in self._groups.values():
            for timer in group.timers.values():
                timer.cancel()
            group.copies, group.timers = [], {}
        await asyncio.gather(*(copy.stop() for copy in copies), *self._stops)


HELPERS = SharedHelpers()
