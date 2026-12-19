
from __future__ import annotations

import itertools
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AbstractSet, Any, Dict, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from src.core.pipeline import plugin_db
from src.core.timeline import index, plugin
from src.core.timeline.model import CLOCK_SKEW
from tests.python.timeline.t14x_support import CONV, Script, notice

MAIN = "main"
_PATH = "/x/{}/{}.jsonl"
MAX_INTERLEAVINGS = 120
MAX_CUTS = 8
_BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)
_SKEW_MS = int(CLOCK_SKEW / timedelta(milliseconds=1))
STEP_MS = 1000
SPACINGS: Mapping[str, int] = {"equal": 0, "inside_skew": _SKEW_MS - 500, "outside_skew": _SKEW_MS + 500}
_EQUAL_MS = 5000

Row = Tuple[Any, ...]
Clock = Mapping[int, int]


class Step(NamedTuple):

    file: str
    method: str
    args: Tuple[Any, ...] = ()
    kwargs: Tuple[Tuple[str, Any], ...] = ()



def human(file: str = MAIN) -> List[Step]:
    return [Step(file, "human")]


def launch(file: str, call: str, agent: str, tool: str = "Agent") -> List[Step]:
    return call_only(file, call, tool) + launch_result(file, call, agent)


def call_only(file: str, call: str, tool: str = "Agent") -> List[Step]:
    return [Step(file, "call", (tool, call), (("subagent_type", "general-purpose"),))]


def launch_result(file: str, call: str, agent: str) -> List[Step]:
    return [Step(file, "result", (call, f"Async agent launched successfully. agentId: {agent}",
                                  {"isAsync": True, "status": "async_launched", "agentId": agent}))]


def sync(file: str, call: str, text: str = "plain sync answer", result: Optional[Dict[str, Any]] = None) -> List[Step]:
    return [Step(file, "call", ("Agent", call), (("subagent_type", "general-purpose"),)),
            Step(file, "result", (call, text) if result is None else (call, text, result))]


def end(agent: str, status: str = "completed", tool_use: str = "", extra: str = "") -> List[Step]:
    return [Step(MAIN, "queue", ("enqueue", notice(agent, status=status, tool_use=tool_use, extra=extra)))]


def send(file: str, call: str, agent: str) -> List[Step]:
    return [Step(file, "call", ("SendMessage", call), (("to", agent), ("message", "go on"))),
            Step(file, "result", (call, "queued", {"success": True}))]


def shell(file: str, call: str, task: str) -> List[Step]:
    return [Step(file, "call", ("Bash", call), (("run_in_background", True),)),
            Step(file, "result", (call, f"Command running in background with ID: {task}", {"backgroundTaskId": task}))]



def stamp_ms(ms: int) -> str:
    return (_BASE + timedelta(milliseconds=ms)).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def spaced(steps: Sequence[Step], ms: int) -> Dict[int, int]:
    return {i: (_EQUAL_MS if ms == 0 else STEP_MS + i * ms) for i in range(len(steps))}



class Rig:

    def __init__(self, clock: Optional[Clock] = None, inherited: AbstractSet[int] = frozenset(), conn: Optional[sqlite3.Connection] = None,
                 conv: str = CONV, state_dir: Optional[Path] = None, batched: bool = False) -> None:
        self.conn = conn or plugin_db.open_db(state_dir or Path(tempfile.mkdtemp()), plugin.TIMELINE)
        self.conv = conv
        self.conv_id = index.conv_id_of(self.conn, conv, "claude")
        self.batched = batched
        self.clock = clock
        self.inherited = frozenset(inherited)
        self.ids: Dict[str, int] = {}
        self.scripts: Dict[str, Script] = {}

    def file_id(self, name: str) -> int:
        if name not in self.ids:
            kind = "conversation" if name == MAIN else "subagent"
            self.ids[name] = index.add_file(self.conn, self.conv_id, _PATH.format(self.conv, name), name, kind)
            self.fresh(name)
        return self.ids[name]

    def fresh(self, name: str) -> None:
        script = Script() if name == MAIN else Script(file_key=name, sidechain=True)
        script.stamp = stamp_ms
        self.scripts[name] = script

    def deliver(self, at: int, step: Step, touched: Optional[Set[str]] = None) -> None:
        file_id = self.file_id(step.file)
        script = self.scripts[step.file]
        script.n = (self.clock[at] if self.clock is not None else STEP_MS * (at + 1)) - 1
        start = script.offset
        events = getattr(script, step.method)(*step.args, **dict(step.kwargs))
        index.apply_events(self.conn, self.conv_id, file_id, events, start, at in self.inherited, touched)
        if touched is None:
            self.conn.commit()

    def deliver_batch(self, steps: Sequence[Step], ats: Sequence[int]) -> None:
        touched: Set[str] = set()
        for at in ats:
            self.deliver(at, steps[at], touched)
        index.resolve_agents(self.conn, self.conv_id, touched, self.file_id(steps[ats[0]].file) if ats else None)
        self.conn.commit()

    def reset(self, name: str) -> None:
        index.drop_file_rows(self.conn, self.file_id(name))
        self.conn.commit()
        self.fresh(name)

    def gone(self, name: str) -> None:
        index.mark_gone(self.conn, self.file_id(name))
        self.conn.commit()

    def rows(self) -> List[Row]:
        found = self.conn.execute(
            "SELECT f.file_key, t.thread_kind, t.task_id, t.tool_use_id, t.status, t.end_off, e.file_key, t.parked, t.agent_id, t.ended_at "
            "FROM threads t JOIN files f ON f.file_id = t.file_id LEFT JOIN files e ON e.file_id = t.end_file_id WHERE t.conv_id = ?",
            (self.conv_id,)).fetchall()
        return sorted(tuple(r) for r in found)

    def agents(self) -> List[Tuple[Any, ...]]:
        return sorted((r[3], r[4]) for r in self.rows() if r[1] == "agent")


def files_of(steps: Sequence[Step]) -> List[str]:
    seen = list(dict.fromkeys(s.file for s in steps))
    return [MAIN] + [f for f in seen if f != MAIN]


def _of(steps: Sequence[Step], name: str, among: Sequence[int]) -> List[int]:
    return [i for i in among if steps[i].file == name]


def deliver_all(steps: Sequence[Step], order: Sequence[int], rig: Optional[Rig] = None, **kw: Any) -> Rig:
    rig = rig or Rig(**kw)
    if not rig.batched:
        for at in order:
            rig.deliver(at, steps[at])
        return rig
    for _, group in itertools.groupby(order, key=lambda at: steps[at].file):
        rig.deliver_batch(steps, list(group))
    return rig


def _chunks(steps: Sequence[Step], name: str, parts: int) -> List[List[int]]:
    mine = _of(steps, name, range(len(steps)))
    size = max(1, -(-len(mine) // parts))
    return [mine[i:i + size] for i in range(0, len(mine), size)]


def _merges(queues: List[List[List[int]]]) -> Iterator[List[int]]:
    live = [q for q in queues if q]
    if not live:
        yield []
        return
    for i, queue in enumerate(live):
        rest = live[:i] + [queue[1:]] + live[i + 1:]
        for tail in _merges(rest):
            yield queue[0] + tail


def orders(steps: Sequence[Step]) -> Dict[str, List[int]]:
    files = files_of(steps)
    out: Dict[str, List[int]] = {"live": list(range(len(steps)))}
    for perm in itertools.permutations(files):
        out["files:" + ",".join(perm)] = [i for name in perm for i in _of(steps, name, range(len(steps)))]
    for parts in (2, 3):
        merges = _merges([_chunks(steps, f, parts) for f in files])
        for n, order in enumerate(itertools.islice(merges, MAX_INTERLEAVINGS)):
            out.setdefault(f"slices{parts}:{n}", order)
    return out


def cuts(n: int, last: bool = False) -> List[int]:
    top = n if last else n - 1
    if top <= MAX_CUTS:
        return list(range(1, top + 1))
    return sorted({1 + round(i * (top - 1) / (MAX_CUTS - 1)) for i in range(MAX_CUTS)})


def resets(steps: Sequence[Step], **kw: Any) -> Dict[str, List[Row]]:
    n = len(steps)
    out: Dict[str, List[Row]] = {}
    for name in files_of(steps):
        rig = deliver_all(steps, range(n), **kw)
        rig.reset(name)
        out[f"reset:{name}"] = deliver_all(steps, _of(steps, name, range(n)), rig).rows()
        for k in cuts(n):
            for mode in ("x_first", "others_first"):
                rig = deliver_all(steps, range(k), **kw)
                if name not in rig.ids:
                    continue
                rig.reset(name)
                mine, others = _of(steps, name, range(n)), [i for i in range(k, n) if steps[i].file != name]
                deliver_all(steps, mine + others if mode == "x_first" else others + mine, rig)
                out[f"reset:{name}@{k}:{mode}"] = rig.rows()
    return out


def gone_back(steps: Sequence[Step], **kw: Any) -> Dict[str, List[Row]]:
    n = len(steps)
    out: Dict[str, List[Row]] = {}
    for name in files_of(steps):
        for k in cuts(n, last=True):
            rig = deliver_all(steps, range(k), **kw)
            if name not in rig.ids:
                continue
            rig.gone(name)
            deliver_all(steps, [i for i in range(k, n) if steps[i].file != name], rig)
            rig.reset(name)
            out[f"goneback:{name}@{k}"] = deliver_all(steps, _of(steps, name, range(n)), rig).rows()
    return out


def matrix(steps: Sequence[Step], **kw: Any) -> Dict[str, List[Row]]:
    out = {name: deliver_all(steps, order, **kw).rows() for name, order in orders(steps).items()}
    out.update(resets(steps, **kw))
    out.update(gone_back(steps, **kw))
    return out


def differing(steps: Sequence[Step], **kw: Any) -> Dict[str, List[Row]]:
    every = matrix(steps, **kw)
    want = every["live"]
    every.update({"batched:" + name: rows for name, rows in matrix(steps, batched=True, **kw).items()})
    bad = {name: rows for name, rows in every.items() if rows != want}
    return {"live": want, **bad} if bad else {}
