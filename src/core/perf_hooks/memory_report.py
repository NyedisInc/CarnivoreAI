
from __future__ import annotations

import asyncio
import functools
import gc
import inspect
import sys
import time
from itertools import repeat
from types import BuiltinFunctionType, CodeType, FunctionType, ModuleType
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple

import structlog

from src.core.perf_hooks import allocator_stats, sampler

logger = structlog.get_logger()

BATCH = 500
MAX_WALK_SECONDS = 30.0
BEAT_SECONDS = 0.002
NO_OWNER = "(no owner found)"
_CODE = (FunctionType, BuiltinFunctionType, type)
_SUSPENDED = (("cr_code", inspect.iscoroutine), ("gi_code", inspect.isgenerator), ("ag_code", inspect.isasyncgen))


class _WalkTimeout(Exception):
    pass


def _module_of(kind: type) -> str:
    module = getattr(kind, "__module__", "")
    return module if isinstance(module, str) else ""


def _type_name(kind: type) -> str:
    module = _module_of(kind)
    return kind.__qualname__ if module in ("builtins", "") else f"{module}.{kind.__qualname__}"


def _entries(value: Any) -> Optional[int]:
    if isinstance(value, functools._lru_cache_wrapper):
        return value.cache_info().currsize
    for kind in (dict, list, set, frozenset, tuple, bytes, bytearray, str):
        if isinstance(value, kind):
            return kind.__len__(value)
    return None


def _code_parts(code: CodeType) -> Tuple[Any, ...]:
    return ((code.co_consts, code.co_names, code.co_linetable, code.co_exceptiontable, code.co_qualname),)


class _Walk:

    def __init__(self) -> None:
        self.modules: List[Tuple[str, ModuleType]] = [
            (name, module) for name, module in list(sys.modules.items()) if isinstance(module, ModuleType)]
        self.seen: Set[int] = {id(sys.modules), id(self.modules), id(self.__dict__)}
        self.seen.update(id(module) for _, module in self.modules)
        self.seen.update(id(vars(module)) for _, module in self.modules)
        self.holders: Dict[str, List[int]] = {}
        self.kinds: Dict[str, type] = {}
        self.types: Dict[type, List[int]] = {}
        self.seen.update((id(self.seen), id(self.holders), id(self.kinds), id(self.types)))
        self.deadline = time.monotonic() + MAX_WALK_SECONDS

    def _count(self, holder: str, objects: List[Any]) -> None:
        if time.monotonic() > self.deadline:
            raise _WalkTimeout
        total, types = 0, self.types
        for kind, size in zip(map(type, objects), map(sys.getsizeof, objects, repeat(0))):
            total += size
            row = types.get(kind)
            if row is None:
                types[kind] = [1, size]
            else:
                row[0] += 1
                row[1] += size
        row = self.holders.setdefault(holder, [0, 0, -1])
        row[0] += len(objects)
        row[1] += total

    def _take(self, objects: Iterable[Any]) -> List[Any]:
        fresh = {id(obj): obj for obj in objects}
        for known in fresh.keys() & self.seen:
            del fresh[known]
        self.seen.update(fresh)
        return list(fresh.values())

    def _name(self, holder: str, value: Any, frontier: Dict[str, List[Any]], named: List[Any]) -> None:
        if not self._take((value,)):
            return
        self._count(holder, [value])
        entries = _entries(value)
        if entries is not None:
            self.holders[holder][2] = max(0, self.holders[holder][2]) + entries
        self.kinds.setdefault(holder, type(value))
        opened = _module_of(type(value)).startswith("src.") and isinstance(getattr(value, "__dict__", None), dict)
        if opened:
            named.append(value)
        else:
            frontier.setdefault(holder, []).append(value)

    def _roots(self) -> Iterator[Tuple[str, Any]]:
        for module_name, module in reversed(self.modules):
            ours = module_name.startswith("src.")
            package = module_name.partition(".")[0] + " (library)"
            for name, value in list(vars(module).items()):
                if isinstance(value, _CODE):
                    home = getattr(value, "__module__", None)
                    if home in (module_name, None) or home not in sys.modules:
                        yield (f"{module_name} (code)" if ours else package), value
                        if ours and isinstance(value, type):
                            yield from ((f"{module_name}.{value.__qualname__}.{attr}", held) for attr, held in list(vars(value).items())
                                        if isinstance(held, (dict, list, set)))
                else:
                    yield (f"{module_name}.{name}" if ours else package), value
                    state = getattr(getattr(value, "state", None), "_state", None) if ours and name == "app" else None
                    if isinstance(state, dict):
                        yield from ((f"{module_name}.app.state.{attr}", held) for attr, held in list(state.items()))

    def _follow(self, frontier: Dict[str, List[Any]], named: List[Any]) -> None:
        self.seen.update((id(frontier), id(named)))
        while frontier or named:
            reached: Dict[str, List[Any]] = {}
            opened: List[Any] = []
            self.seen.update((id(reached), id(opened)))
            for owner in named:
                label = _type_name(type(owner))
                self.seen.add(id(owner.__dict__))
                self._count(label, [owner.__dict__])
                for attr, value in list(owner.__dict__.items()):
                    self._name(f"{label}.{attr}", value, reached, opened)
                reached.setdefault(label, []).append(owner)
            for holder, objects in frontier.items():
                for start in range(0, len(objects), BATCH):
                    batch = objects[start:start + BATCH]
                    fresh = self._take(gc.get_referents(*batch, *(part for obj in batch if type(obj) is CodeType for part in _code_parts(obj))))
                    if fresh:
                        self._count(holder, fresh)
                        reached.setdefault(holder, []).extend(fresh)
            frontier, named = reached, opened

    def run(self) -> bool:
        try:
            frontier: Dict[str, List[Any]] = {}
            named: List[Any] = []
            for holder, value in self._roots():
                self._name(holder, value, frontier, named)
            self._follow(frontier, named)
            self._leftovers()
        except _WalkTimeout:
            return False
        return True

    def _leftovers(self) -> None:
        tracked = gc.get_objects()
        self.seen.update((id(tracked), id(sys._getframe())))
        frontier: Dict[str, List[Any]] = {}
        for obj in tracked:
            if id(obj) in self.seen:
                continue
            label = f"{_type_name(type(obj))} (running)" if _module_of(type(obj)).startswith("src.") else next(
                (f"{sampler.frame_label(getattr(obj, code).co_filename, getattr(obj, code).co_name)} (running)"
                 for code, is_kind in _SUSPENDED if is_kind(obj)), None)
            if label is not None:
                self._count(label, self._take((obj,)))
                frontier.setdefault(label, []).append(obj)
        self._follow(frontier, [])
        for start in range(0, len(tracked), BATCH):
            fresh = self._take(tracked[start:start + BATCH])
            if fresh:
                self._count(NO_OWNER, fresh)
                self._follow({NO_OWNER: fresh}, [])


def _module_name(holder: str) -> str:
    parts = holder.split(" (")[0].split(".")
    for end in range(len(parts), 0, -1):
        name = ".".join(parts[:end])
        if name in sys.modules:
            return name
    return holder


def _tables(walk: _Walk, top: int) -> Dict[str, Any]:
    modules: Dict[str, List[int]] = {}
    for holder, (objects, size, _) in walk.holders.items():
        row = modules.setdefault(_module_name(holder), [0, 0])
        row[0] += objects
        row[1] += size
    holders = sorted(walk.holders.items(), key=lambda kv: -kv[1][1])[:top]
    return {
        "modules": [{"module": name, "objects": n, "bytes": size}
                    for name, (n, size) in sorted(modules.items(), key=lambda kv: -kv[1][1])[:top]],
        "holders": [{"holder": name, "type": _type_name(walk.kinds[name]) if name in walk.kinds else None,
                     "entries": None if entries < 0 else entries, "objects": n, "bytes": size}
                    for name, (n, size, entries) in holders],
        "types": [{"type": _type_name(kind), "count": n, "bytes": size}
                  for kind, (n, size) in sorted(walk.types.items(), key=lambda kv: -kv[1][1])[:top]],
    }


def take(top: int) -> Dict[str, Any]:
    with sampler.one_at_a_time():
        answer: Dict[str, Any] = {
            "process": allocator_stats.footprint(), "malloc": allocator_stats.malloc(),
            "python_arenas": allocator_stats.python_arenas(), "sqlite": allocator_stats.sqlite()}
        begun = time.perf_counter()
        walk = _Walk()
        complete = walk.run()
        answer["walk"] = {
            "objects": sum(row[0] for row in walk.types.values()), "bytes": sum(row[1] for row in walk.types.values()),
            "seconds": round(time.perf_counter() - begun, 3), "complete": complete}
        answer.update(_tables(walk, top))
        return answer


class _Punctuality:

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.worst = 0.0
        self.due = loop.time() + BEAT_SECONDS
        self.handle = loop.call_at(self.due, self._beat)

    def _beat(self) -> None:
        now = self.loop.time()
        self.worst = max(self.worst, now - self.due)
        self.due = now + BEAT_SECONDS
        self.handle = self.loop.call_at(self.due, self._beat)

    def stop(self) -> float:
        self.handle.cancel()
        return round(1000 * max(self.worst, self.loop.time() - self.due), 1)


async def report(top: int = sampler.DEFAULT_TOP) -> Dict[str, Any]:
    beat = _Punctuality(asyncio.get_running_loop())
    try:
        answer = await sampler.on_own_thread(lambda: take(min(sampler.MAX_TOP, max(1, top))), "perf-memory")
    finally:
        stood_still = beat.stop()
    answer["stood_still_ms"] = stood_still
    logger.info("perf_memory_done", stood_still_ms=stood_still, footprint=answer["process"]["footprint_bytes"], **answer["walk"])
    return answer
