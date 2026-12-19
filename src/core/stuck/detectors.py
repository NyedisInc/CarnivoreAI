
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional

from src.core.stuck import constants as C
from src.core.stuck.allow import matches_allow
from src.core.stuck.facts import ParkedFact, ShellFact, StuckInputs
from src.core.stuck.model import StuckItem, agent_identity, command_identity, iso_second
from src.core.timers.redact import redact

_SLEEP_LOOP = re.compile(r"\b(while|until|for)\b.*\bsleep\s+\d", re.S)
_WATCHING = re.compile(r"(^|[\s;&|(])(tail\s+-\S*[fF]|watch|nodemon|fswatch|inotifywait|entr)\b|--watch\b|--follow\b")
_OWN_LOG = re.compile(r"(?<![0-9&>])>>?\s*(?!&)[^\s&|]|\|\s*tee\b")
_BUFFERED_PIPE = re.compile(r"\bpython3?\b(?!.*\s-u\b).*\|")


def _clean(text: Optional[str]) -> str:
    return " ".join(redact(text or "").split())


def _limit(text: Optional[str]) -> str:
    flat = _clean(text)
    return flat if len(flat) <= C.MAX_DETAIL_CHARS else flat[: C.MAX_DETAIL_CHARS - 1] + "~"


def _shell_ident(shell: ShellFact) -> str:
    return "shell:%d:%d" % (shell.pid, int(shell.start.timestamp()) if shell.start else 0)


def _shell_item(kind: str, shell: ShellFact, since: Optional[datetime]) -> StuckItem:
    identity = shell.command_hash or (command_identity(shell.text) if shell.text else "process:" + _shell_ident(shell))
    return StuckItem(kind, since, _limit(shell.text), (shell.pid,), _shell_ident(shell), shell.text, identity)


def _live_shells(inputs: StuckInputs) -> List[ShellFact]:
    return [s for s in inputs.shells or () if not s.is_monitor and not s.is_server and s.start is not None]


def quiet_by_design(text: str) -> bool:
    return bool(_WATCHING.search(text) or _OWN_LOG.search(text) or _BUFFERED_PIPE.search(text))


def leftover_shells(inputs: StuckInputs) -> List[StuckItem]:
    if inputs.leftover_tasks is None:
        return []
    return [_shell_item(C.KIND_LEFTOVER_SHELL, s, s.start) for s in _live_shells(inputs)
            if s.task_id in inputs.leftover_tasks and inputs.now - s.start >= C.LEFTOVER_MIN_AGE]


def sleep_loops(inputs: StuckInputs) -> List[StuckItem]:
    if inputs.owner_state is None:
        return []
    found = []
    for shell in _live_shells(inputs):
        owner = shell.owner
        if owner is None or owner in inputs.exempt_agents or not _SLEEP_LOOP.search(shell.text):
            continue
        if inputs.owner_state.get(owner, C.OWNER_UNKNOWN) not in (C.OWNER_PARKED, C.OWNER_DONE):
            continue
        if inputs.now - shell.start >= C.SLEEP_LOOP_MIN_AGE:
            found.append(_shell_item(C.KIND_SLEEP_LOOP, shell, shell.start))
    return found


def _on_timer(shell: ShellFact, now: datetime) -> bool:
    if shell.timer_start is None or shell.timer_until is None or shell.output_at is None or shell.start is None:
        return False
    anchor = max(shell.start, shell.output_at)
    in_window = shell.output_at - C.TIMER_START_SLACK <= shell.timer_start <= anchor + C.TIMER_START_SLACK
    return in_window and now < shell.timer_until


def long_shells(inputs: StuckInputs) -> List[StuckItem]:
    found = []
    for shell in _live_shells(inputs):
        if shell.output_at is None or shell.follows_log or quiet_by_design(shell.text) or _on_timer(shell, inputs.now):
            continue
        if inputs.now - shell.start >= C.SHELL_MIN_AGE and inputs.now - shell.output_at >= C.SHELL_QUIET:
            found.append(_shell_item(C.KIND_LONG_SHELL, shell, shell.output_at))
    return found


def parked_waits(inputs: StuckInputs) -> List[StuckItem]:
    found = []
    for fact in inputs.parked or ():
        if fact.agent_id in inputs.exempt_agents or inputs.now - fact.since < C.PARKED_WAIT:
            continue
        label = _clean(fact.description or fact.agent_id)
        match = label if label == fact.agent_id else "%s %s" % (label, fact.agent_id)
        found.append(StuckItem(C.KIND_PARKED_WAIT, fact.since, _limit(label), fact.pids, "parked:" + fact.agent_id, match,
                               agent_identity(fact.agent_id)))
    return found


def frozen_pane(inputs: StuckInputs) -> List[StuckItem]:
    since = inputs.pane_unchanged_since
    if inputs.registry_busy is not True or inputs.session_monitor is not False or since is None:
        return []
    if inputs.now - since < C.FROZEN_PANE:
        return []
    digest = inputs.pane_digest
    return [StuckItem(C.KIND_FROZEN_PANE, since, "busy, but the screen has not changed", (), "frozen", "",
                      "screen:" + digest if digest else "")]


def open_tool_call(inputs: StuckInputs) -> List[StuckItem]:
    if inputs.open_tool is None or inputs.registry_busy is not True or inputs.session_monitor is not False:
        return []
    name, called_at = inputs.open_tool
    if name in C.AGENT_TOOL_NAMES or inputs.now - called_at < C.OPEN_TOOL_CALL:
        return []
    return [StuckItem(C.KIND_OPEN_TOOL_CALL, called_at, _limit("%s has not returned" % name), (), "tool:" + name, _clean(name),
                      "call:%s:%s" % (name, iso_second(called_at)))]


def codex_silent(inputs: StuckInputs) -> List[StuckItem]:
    at, screen = inputs.codex_output_at, inputs.pane_unchanged_since
    if inputs.codex_busy is not True or at is None or screen is None:
        return []
    since = max(at, screen)
    if inputs.now - since < C.CODEX_SILENT:
        return []
    rollout = inputs.codex_rollout
    identity = "rollout:%s:%s" % (hashlib.sha256(rollout.encode("utf-8", "replace")).hexdigest()[:32], iso_second(at)) if rollout else ""
    return [StuckItem(C.KIND_CODEX_SILENT, since, "no output from this turn", (), "codex", "", identity)]


def stalled_agents(inputs: StuckInputs) -> List[StuckItem]:
    return [StuckItem(C.KIND_STALLED_AGENT, s.since, _limit(s.description or s.agent_id), (), "stalled:" + s.agent_id,
                      _clean(s.description), agent_identity(s.agent_id)) for s in inputs.stalled]


def measured_kinds(inputs: StuckInputs) -> FrozenSet[str]:
    kinds = {C.KIND_STALLED_AGENT}
    if inputs.shells is not None:
        kinds.add(C.KIND_LONG_SHELL)
        if inputs.leftover_tasks is not None:
            kinds.add(C.KIND_LEFTOVER_SHELL)
        if inputs.owner_state is not None:
            kinds.add(C.KIND_SLEEP_LOOP)
    if inputs.parked is not None:
        kinds.add(C.KIND_PARKED_WAIT)
    if inputs.registry_busy is not None and inputs.session_monitor is not None:
        kinds.update({C.KIND_FROZEN_PANE, C.KIND_OPEN_TOOL_CALL})
    if inputs.codex_busy is not None and inputs.codex_output_at is not None:
        kinds.add(C.KIND_CODEX_SILENT)
    return frozenset(kinds)


def order_items(items: Iterable[StuckItem], limit: int = C.MAX_ITEMS_SEEN) -> List[StuckItem]:
    order = {kind: i for i, kind in enumerate(C.ALL_KINDS)}
    return sorted(items, key=lambda it: (order[it.kind], it.since is None, it.since, it.ident))[:limit]


_DETECTORS: tuple[Callable[[StuckInputs], List[StuckItem]], ...] = (
    leftover_shells, sleep_loops, long_shells, parked_waits, stalled_agents, frozen_pane, open_tool_call, codex_silent,
)


def evaluate(inputs: StuckInputs) -> List[StuckItem]:
    by_ident: Dict[str, StuckItem] = {}
    for detect in _DETECTORS:
        for item in detect(inputs):
            if item.ident not in by_ident and not matches_allow(item.match_text, inputs.allow):
                by_ident[item.ident] = item
    return order_items(by_ident.values())
