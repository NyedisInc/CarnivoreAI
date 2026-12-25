
from __future__ import annotations

import asyncio
import json
import math
import time
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Dict, List, Mapping, Optional, Union

import structlog

from src.core.mcp.protocol import METHOD_NOT_FOUND, _error
from src.core.sessions import session_events
from src.core.shared_helpers import saved_copy
from src.core.shared_helpers.launch_file import FOLDER_NAME
from src.core.shared_helpers.named import Helper
from src.core.shared_helpers.process import LISTS, NOT_SUPPORTED, HelperProcess
from src.core.shared_helpers.saved_copy import SavedCopy
from src.core.shared_helpers.start import HelperError, prepare

logger = structlog.get_logger()

IDLE_S = 600.0
SPARE_IDLE_S = 60.0
SPARE_AFTER_S = 1.0
MAX_COPIES = 3
MAX_OPEN_CALLS = 32
BACKOFF_FIRST_S = 1.0
BACKOFF_MAX_S = 60.0
BACKOFF_WAIT_S = 2.0
AGENT_CHECK_S = 30.0

FORWARDED = frozenset({"tools/call", "tools/list", "prompts/get", "prompts/list", "resources/read", "resources/list",
                       "resources/templates/list", "completion/complete"})
LIST_METHODS = frozenset(method for methods in LISTS.values() for method in methods)


@dataclass(frozen=True)
class Agent:

    key: str
    folder: Optional[str]
    pane: Callable[[], Optional[str]]


@dataclass
class _Group:

    copies: List[HelperProcess] = field(default_factory=list)
    failures: int = 0
    retry_at: float = 0.0
    agent: Optional[Agent] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    freed: asyncio.Event = field(default_factory=asyncio.Event)
    timers: Dict[HelperProcess, asyncio.TimerHandle] = field(default_factory=dict)


def _saved_folder() -> Path:
    from src.config import settings

    return settings.get_state_dir() / FOLDER_NAME


def _own_key(name: str, agent_key: str) -> str:
    return f"{name}\n{agent_key}"


def _save(folder: Path, name: str, digest: str, copy: HelperProcess) -> SavedCopy:
    lists: Dict[str, Optional[bytes]] = {method: json.dumps(result).encode("ascii") for method, result in copy.lists.items()}
    made = SavedCopy(copy.initialize_result(), {**dict.fromkeys(copy.refused), **lists})
    saved_copy.store(folder, name, digest, made)
    return made


class SharedHelpers:

    def __init__(self, clock: Callable[[], float] = time.monotonic, folder: Callable[[], Path] = _saved_folder) -> None:
        self._clock = clock
        self._folder = folder
        self._groups: Dict[str, _Group] = {}
        self._stops: set["asyncio.Task[None]"] = set()
        self._agent_timer: Optional[asyncio.TimerHandle] = None
        self._leave_events: Optional[Callable[[], None]] = None

    def _copies(self, key: str) -> List[HelperProcess]:
        group = self._groups.get(key)
        return [c for c in group.copies if not c.closed] if group else []

    async def connect(self, helper: Helper, agent: Agent) -> dict:
        if helper.per_agent:
            self._end_agents(lambda other: other.key == agent.key, helper.name)
            return (await self._saved(helper)).hello
        group = self._groups.setdefault(helper.name, _Group())
        fresh = (await asyncio.to_thread(prepare, helper)).made_from
        async with group.lock:
            for old in self._copies(helper.name):
                if old.made_from != fresh and not old.calls:
                    group.copies.remove(old)
                    await old.stop()
            copy = next(iter(self._copies(helper.name)), None) or await self._start(helper, group)
            return copy.initialize_result()

    async def _saved(self, helper: Helper) -> SavedCopy:
        folder = self._folder()
        digest = (await asyncio.to_thread(prepare, helper)).digest()
        saved = await asyncio.to_thread(saved_copy.load, folder, helper.name, digest)
        if saved is not None:
            return saved
        group = self._groups.setdefault(helper.name, _Group())
        async with group.lock:
            saved = await asyncio.to_thread(saved_copy.load, folder, helper.name, digest)
            if saved is None:
                copy = await self._start(helper, group)
                saved = await asyncio.to_thread(_save, folder, helper.name, digest, copy)
                group.failures = 0
                self._drop(group, copy)
        return saved

    async def request(self, helper: Helper, agent: Agent, owner: str,
                      message: Mapping[str, Any]) -> AsyncGenerator[Union[dict, bytes, None], None]:
        key = _own_key(helper.name, agent.key) if helper.per_agent else helper.name
        method, caller_id = message.get("method"), message.get("id")
        if method not in FORWARDED:
            yield _error(caller_id, METHOD_NOT_FOUND, NOT_SUPPORTED)
            return
        params = message.get("params")
        if not (isinstance(params, dict) and params.get("cursor")):
            known = next((c.lists[method] for c in self._copies(key) if method in c.lists), None)
            if known is not None:
                yield {"jsonrpc": "2.0", "id": caller_id, "result": known}
                return
            if helper.per_agent and method in LIST_METHODS and not any(c.lists_changed for c in self._copies(key)):
                lists = (await self._saved(helper)).lists
                if method in lists:
                    text = lists[method]
                    yield (_error(caller_id, METHOD_NOT_FOUND, "Method not found") if text is None else
                           b'{"jsonrpc":"2.0","id":' + json.dumps(caller_id).encode("ascii") + b',"result":' + text + b"}")
                    return
        group = self._groups.setdefault(key, _Group(agent=agent if helper.per_agent else None))
        copy = await self._copy_for_call(key, group, helper)
        if timer := group.timers.pop(copy, None):
            timer.cancel()
        async with aclosing(copy.call(owner, message)) as answers:
            async for answer in answers:
                if answer is not None and "result" in answer:
                    group.failures = 0
                yield answer

    async def _copy_for_call(self, key: str, group: _Group, helper: Helper) -> HelperProcess:
        if group.agent is not None:
            return await self._own_copy(key, group, helper)
        copies = self._copies(key)
        if copies and all(c.calls for c in copies) and (len(copies) < MAX_COPIES or any(c.abandoned() for c in copies)):
            group.freed.clear()
            try:
                await asyncio.wait_for(group.freed.wait(), SPARE_AFTER_S)
            except TimeoutError:
                pass
        async with group.lock:
            copies = self._copies(key)
            if len(copies) >= MAX_COPIES and all(c.calls for c in copies):
                if left := next((c for c in copies if c.abandoned()), None):
                    self._drop(group, left)
                    copies.remove(left)
            if sum(len(c.calls) for c in copies) >= MAX_OPEN_CALLS:
                raise HelperError(f"the {helper.name} helper has too many calls open; try again in a moment")
            free = next((c for c in copies if not c.calls), None)
            if free is None and len(copies) < MAX_COPIES:
                free = await self._start(helper, group)
            return free or min(copies, key=lambda c: len(c.calls))

    async def _own_copy(self, key: str, group: _Group, helper: Helper) -> HelperProcess:
        self._watch_agents()
        async with group.lock:
            copy = next(iter(self._copies(key)), None) or await self._start(helper, group)
            if self._groups.get(key) is not group:
                self._drop(group, copy)
                raise HelperError(f"the {helper.name} helper was ended with its agent")
            if len(copy.calls) >= MAX_OPEN_CALLS:
                raise HelperError(f"the {helper.name} helper has too many calls open; try again in a moment")
            return copy

    async def _start(self, helper: Helper, group: _Group) -> HelperProcess:
        name = helper.name
        wait = group.retry_at - self._clock()
        if wait > BACKOFF_WAIT_S:
            raise HelperError(f"the {name} helper keeps stopping; it can be started again in {math.ceil(wait)} seconds")
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            start = await asyncio.to_thread(prepare, helper, group.agent.folder if group.agent else None)
            copy = HelperProcess(name, start, on_free=lambda free: self._freed(group, free),
                                 on_stuck=lambda hung: self._drop(group, hung), on_exit=lambda gone: self._ended(group, gone))
            await copy.start(read_lists=group.agent is None)
        except HelperError:
            self._failed(name, group)
            raise
        group.copies.append(copy)
        logger.info("shared_helper_started", helper=name, copies=len(group.copies), agent=group.agent.key if group.agent else None)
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
        if group.agent is not None:
            return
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

    def _watch_agents(self) -> None:
        if any(group.agent for group in self._groups.values()):
            if self._leave_events is None:
                self._leave_events = session_events.subscribe(self._on_session_event)
            if self._agent_timer is None:
                self._agent_timer = asyncio.get_running_loop().call_later(AGENT_CHECK_S, self._check_agents)
        elif self._leave_events is not None:
            self._leave_events()
            self._leave_events = None

    def _check_agents(self) -> None:
        self._agent_timer = None
        self._end_agents(lambda agent: agent.pane() is None)
        self._watch_agents()

    async def _on_session_event(self, event: session_events.SessionEvent) -> None:
        if event.kind == session_events.ENDED:
            self._end_agents(lambda agent: agent.pane() in (None, event.tmux_name))

    def _end_agents(self, gone: Callable[[Agent], bool], name: Optional[str] = None) -> None:
        for key, group in list(self._groups.items()):
            if group.agent is not None and gone(group.agent) and (name is None or key == _own_key(name, group.agent.key)):
                del self._groups[key]
                for copy in list(group.copies):
                    self._drop(group, copy)

    def cancel(self, name: str, agent_key: str, owner: str, caller_id: Any, reason: Any = None) -> bool:
        copies = self._copies(name) + self._copies(_own_key(name, agent_key))
        return any(copy.cancel(owner, caller_id, reason) for copy in copies)

    def end_calls(self) -> int:
        return sum(copy.end_calls() for group in self._groups.values() for copy in group.copies)

    async def stop_all(self) -> None:
        copies = [copy for group in self._groups.values() for copy in group.copies]
        for group in self._groups.values():
            for timer in group.timers.values():
                timer.cancel()
            group.copies, group.timers = [], {}
        if self._agent_timer is not None:
            self._agent_timer.cancel()
            self._agent_timer = None
        if self._leave_events is not None:
            self._leave_events()
            self._leave_events = None
        await asyncio.gather(*(copy.stop() for copy in copies), *self._stops)


HELPERS = SharedHelpers()
