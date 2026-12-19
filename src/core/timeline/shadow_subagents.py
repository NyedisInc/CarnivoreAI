
from __future__ import annotations

from collections import Counter
from functools import partial
from pathlib import Path
from typing import AbstractSet, Any, Dict, FrozenSet, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

import structlog

from src.core.timeline.agent_facts import AgentFacts
from src.core.timeline import index, index_read, index_states, model, shadow_agent_aliases as joins, shadow_common
from src.core.timeline.index_states import STATUS_UNKNOWN
from src.core.timeline.shadow_agent_proofs import (BUG_FILE_MISSING, BUG_INLINE_UNLISTED, BUG_NEVER_RAN, BUG_REJECTED_END, EXCLUDE_PENDING, FIELD_END,
                                                   GAP_UNRECORDED, OPEN, PARKED, UNKNOWN_PREFIX, UNMEASURED, ended, unknown, end_covers_activity, rejected_unread,
                                                   unlistable)
from src.core.timeline.shadow_agent_files import AGENT_PREFIX, TRANSCRIPT_SUFFIX, agent_facts, agent_files_on_disk, workflow_agent_sizes
from src.core.timeline.reader_shadow import FIELD_PRESENT, SHADOWS, Answer, Diff, Explain, KnownBugs, ReaderShadows
from src.core.timeline.shadow_worker import WORKER, ShadowWorker

logger = structlog.get_logger(__name__)

CONSUMER: str = "subagents"
BUG_PARKED, BUG_NESTED_END = "parked_end", "nested_end_unread"
KNOWN = KnownBugs(
    names={BUG_PARKED: "old reader reads a parked (#3101) notice as the agent's end; the timeline keeps the thread running",
           BUG_NESTED_END: "old reader looks in a spawner's file only for a meta with parentAgentId, so a nested agent's recorded end reads silent",
           BUG_FILE_MISSING: "the agent's transcript file was cleaned up; the old reader lists agents from files only, the index kept the end",
           BUG_NEVER_RAN: "a call rejected before launch (failed, no agent id) never had a file, so the old reader cannot list it",
           BUG_REJECTED_END: "an agent that ran and whose call then ended in an errored result naming no agent id: the old reader cannot attach that end, so it stays silent",
           BUG_INLINE_UNLISTED: "a finished agent of the old inline format (2025) wrote no agent file; the old reader lists files only"},
    gaps={GAP_UNRECORDED: "a run whose launch result was never written and whose agent file names no call: a thread with no agent id and an old row with no thread"})
SKIP_UNMEASURED, SKIP_FILES = "old_unmeasured", "files_unreadable"
SKIP_UNINDEXED, SKIP_BEHIND, SKIP_MOVED, SKIP_QUEUE = (shadow_common.SKIP_UNINDEXED, shadow_common.SKIP_BEHIND,
                                                       shadow_common.SKIP_MOVED, shadow_common.SKIP_QUEUE)
EXCLUDE_CAP, EXCLUDE_UNREADABLE = "beyond_index_cap", "unreadable"
EXCLUDE_UNMEASURED: str = "parked_unmeasured"
_UNKNOWN_BUT_OPEN = frozenset({"silent", "process_restarted"})
OLD_RUNNING, OLD_UNKNOWN = "running", "unknown"
FILE_MAIN: str = model.FILE_KEY_MAIN


class Snapshot(NamedTuple):

    parent_size: int
    agents: Tuple[Tuple[str, int], ...]


def _timeline_state(thread: Mapping[str, Any]) -> str:
    status = thread["status"]
    if status == index.STATUS_RUNNING:
        return OPEN
    if status == index_states.STATUS_PARKED:
        return PARKED
    if status == STATUS_UNKNOWN:
        reason = thread.get("status_reason")
        return unknown(reason) if reason in _UNKNOWN_BUT_OPEN or reason == index_states.REASON_NO_FILE else UNMEASURED
    return ended(status)


def timeline_answer(rows: Mapping[str, Any]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    out: Dict[str, Dict[str, Dict[str, Any]]] = {"agents": {}, "workflows": {}}
    best: Dict[Tuple[str, str], Tuple[Optional[str], int]] = {}
    for thread in rows["threads"]:
        bucket = {index.THREAD_AGENT: "agents", index.THREAD_WORKFLOW: "workflows"}.get(thread["kind"])
        if bucket is None:
            continue
        at = thread["end_off"] if thread["end_off"] is not None else -1
        key = (bucket, thread["task_id"])
        end_file = thread.get("end_file_key", thread.get("file_key"))
        if key in best and (best[key][0] != end_file or best[key][1] >= at):
            continue
        best[key] = (end_file, at)
        out[bucket][thread["task_id"]] = {FIELD_END: _timeline_state(thread),
                                          "tool_use_id": thread["tool_use_id"], "agent_id": thread.get("agent_id"),
                                          "file_key": thread.get("file_key"), "end_file_key": thread.get("end_file_key"), "ended_at": thread.get("ended_at"), "started_at": thread.get("started_at"), "later_turn": bool(thread.get("later_turn")), "parked": bool(thread.get("parked")), "start": thread.get("start_off") or 0}
    return out


def old_answer(result: Any) -> Tuple[Dict[str, Dict[str, str]], Dict[str, str]]:
    answer: Dict[str, Dict[str, str]] = {}
    excluded: Dict[str, str] = {}
    for row in result.subagents:
        if row.status == "done":
            answer[row.id] = {FIELD_END: ended(row.end_status)}
        elif row.status == OLD_RUNNING:
            answer[row.id] = {FIELD_END: OPEN}
        elif row.status == OLD_UNKNOWN and row.status_reason in _UNKNOWN_BUT_OPEN:
            answer[row.id] = {FIELD_END: unknown(row.status_reason)}
        else:
            excluded[row.id] = f"{EXCLUDE_UNREADABLE}:{row.status_reason}"
    return answer, excluded


class _Aligned(NamedTuple):

    old: Answer
    new: Answer
    parked: FrozenSet[str]
    capped_out: int
    nested: FrozenSet[str] = frozenset()
    rejected: FrozenSet[str] = frozenset()
    pending: int = 0
    pairs: Mapping[str, str] = {}
    unmeasured: int = 0


def _aligned(old: Answer, timeline: Mapping[str, Mapping[str, Any]], listed_all: bool, calls: Mapping[str, Optional[str]],
             excluded_ids: AbstractSet[str] = frozenset(), index_capped: bool = False,
             nestable: AbstractSet[str] = frozenset(), activity: Optional[Mapping[str, Any]] = None,
             silent: AbstractSet[str] = frozenset(), started: Optional[Mapping[str, Any]] = None) -> _Aligned:
    activity = activity or {}
    maps = joins.aliases_of(timeline)
    new: Dict[str, Dict[str, str]] = {}
    kept: Dict[str, Dict[str, str]] = {}
    claimed = joins.claimed_by(maps, excluded_ids, calls)
    parked: Set[str] = set()
    nested: Set[str] = set()
    rejected: Set[str] = set()
    capped_out = 0
    unjoined: Set[str] = set()
    for key in old:
        name = joins.resolve(maps, key, calls.get(key))
        if name is None and index_capped:
            capped_out += 1
            continue
        kept[key] = old[key]
        if name is None and key in silent:
            unjoined.add(key)
        if name is not None:
            claimed.update(joins.launches_of(maps, name))
            new[key] = {FIELD_END: timeline[name][FIELD_END]}
            if timeline[name]["parked"]:
                parked.add(key)
            row = timeline[name]
            if (key in nestable and row.get("file_key") not in (None, FILE_MAIN) and row.get("end_file_key") == row.get("file_key")
                    and end_covers_activity(row.get("ended_at"), activity.get(key))):
                nested.add(key)
            if rejected_unread(row, key in silent, activity.get(key)):
                rejected.add(key)
    only_new, pending = joins.timeline_only(timeline, claimed) if listed_all else ({}, 0)
    new.update(only_new)
    cannot_say = [key for key, state in new.items() if state[FIELD_END] == UNMEASURED]
    for key in cannot_say:
        del new[key]
        kept.pop(key, None)
    return _Aligned(kept, new, frozenset(parked), capped_out, frozenset(nested), frozenset(rejected), pending, joins.pairs_of(timeline, claimed, unjoined, started or {}), len(cannot_say))


def _explainer(parked: FrozenSet[str], nested: FrozenSet[str] = frozenset(),
               unlistable_by_thread: Optional[Mapping[str, str]] = None, rejected: FrozenSet[str] = frozenset(),
               pairs: Optional[Mapping[str, str]] = None) -> Explain:
    unlistable_by_thread = unlistable_by_thread or {}
    paired_threads, paired_olds = set(pairs or {}), set((pairs or {}).values())

    def explain(diff: Diff) -> Optional[str]:
        if diff.field == FIELD_PRESENT and diff.old is False and diff.new is True:
            return GAP_UNRECORDED if diff.key in paired_threads else unlistable_by_thread.get(diff.key)
        if diff.field == FIELD_PRESENT and diff.old is True and diff.new is False:
            return GAP_UNRECORDED if diff.key in paired_olds else None
        if diff.field != FIELD_END:
            return None
        if diff.key in parked and diff.new == PARKED and str(diff.old).startswith("ended:"):
            return BUG_PARKED
        found_no_end = diff.old == OPEN or str(diff.old).startswith(UNKNOWN_PREFIX)
        if diff.key in nested and found_no_end and str(diff.new).startswith("ended:"):
            return BUG_NESTED_END
        if diff.key in rejected and found_no_end and str(diff.new).startswith("ended:"):
            return BUG_REJECTED_END
        return None

    return explain


def compare(shadows: ReaderShadows, conv: str, result: Any, rows: Mapping[str, Any], calls: Mapping[str, Optional[str]],
            unparented: FrozenSet[str] = frozenset(),
            on_disk: Optional[FrozenSet[str]] = None) -> None:
    old, excluded = old_answer(result)
    timeline = timeline_answer(rows)["agents"]
    index_capped = rows.get("agents_capped", len(rows["threads"]) >= index_read.MAX_THREADS)
    silent = {row.id for row in result.subagents if row.status == OLD_UNKNOWN and row.status_reason in _UNKNOWN_BUT_OPEN}
    no_end = silent | {row.id for row in result.subagents if row.status == OLD_RUNNING and row.status_reason == "no_end_recorded"}
    activity = {row.id: row.last_activity_at for row in result.subagents}
    started = {row.id: row.started_at for row in result.subagents}
    aligned = _aligned(old, timeline, result.counts.total <= result.counts.listed and not index_capped, calls, set(excluded), index_capped,
                       no_end & unparented, activity, no_end, started)
    for reason, count in Counter(excluded.values()).items():
        shadows.exclude(CONSUMER, reason, count)
    shadows.exclude(CONSUMER, EXCLUDE_CAP, aligned.capped_out)
    shadows.exclude(CONSUMER, EXCLUDE_PENDING, aligned.pending)
    shadows.exclude(CONSUMER, EXCLUDE_UNMEASURED, aligned.unmeasured)
    shadows.observe(CONSUMER, conv, aligned.old, aligned.new, KNOWN,
                    _explainer(aligned.parked, aligned.nested, unlistable(timeline, on_disk), aligned.rejected, aligned.pairs))


def begin(conv: str, parent: Path, files: Any = None, *, shadows: ReaderShadows = SHADOWS) -> Optional[Snapshot]:
    if not shadows.due(CONSUMER, conv):
        return None
    from src.core.subagents.reader import subagents_dir_for  # noqa: PLC0415
    from src.core.subagents.scan_inputs import read_agent_files_signature  # noqa: PLC0415

    try:
        parent_size = parent.stat().st_size
    except OSError:
        shadows.skip(CONSUMER, SKIP_MOVED)
        return None
    signature = files if files is not None else read_agent_files_signature(subagents_dir_for(parent))
    if signature is None:
        shadows.skip(CONSUMER, SKIP_FILES)
        return None
    agents = tuple((name[len(AGENT_PREFIX):-len(TRANSCRIPT_SUFFIX)], times[0]) for name, times in signature
                   if times is not None and name.endswith(TRANSCRIPT_SUFFIX) and times[0] > 0)
    return Snapshot(parent_size, agents + workflow_agent_sizes(subagents_dir_for(parent)))


def submit(conv: str, parent: Path, result: Any, snapshot: Optional[Snapshot], *, state_dir: Optional[Path] = None,
           shadows: ReaderShadows = SHADOWS, worker: ShadowWorker = WORKER, facts: Optional[AgentFacts] = None) -> None:
    if snapshot is not None and not worker.submit(partial(observe, conv, parent, result, snapshot, state_dir=state_dir, shadows=shadows, facts=facts)):
        shadows.skip(CONSUMER, SKIP_QUEUE)


def observe(conv: str, parent: Path, result: Any, snapshot: Snapshot, *, state_dir: Optional[Path] = None,
            shadows: ReaderShadows = SHADOWS, facts: Optional[AgentFacts] = None) -> None:
    try:
        if not shadows.enabled():
            return
        if result.state != "ok" or result.counts is None:
            shadows.skip(CONSUMER, SKIP_UNMEASURED)
            return
        if state_dir is None:
            from src.config import settings  # noqa: PLC0415

            state_dir = Path(settings.get_state_dir())
        _compare_at_rest(shadows, conv, parent, result, state_dir, snapshot, facts)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        logger.error("timeline_subagents_shadow_bug", error=type(exc).__name__, exc_info=True)


def _at_rest(progress: Mapping[str, int], parent: Path, snapshot: Snapshot, copies: Optional[Mapping[str, Sequence[int]]] = None) -> Optional[str]:
    main = progress.get("main")
    if main is None or main < snapshot.parent_size or _agents_behind(progress, snapshot, copies):
        return SKIP_BEHIND
    if main > snapshot.parent_size or parent.stat().st_size != snapshot.parent_size:
        return SKIP_MOVED
    return None


def _agents_behind(progress: Mapping[str, int], snapshot: Snapshot, copies: Optional[Mapping[str, Sequence[int]]]) -> bool:
    sizes: Dict[str, list] = {}
    for agent, size in snapshot.agents:
        sizes.setdefault(agent, []).append(size)
    for agent, seen in sizes.items():
        if copies is not None and agent in copies:
            done = list(copies[agent]) + [-1] * (len(seen) - len(copies[agent]))
        else:
            done = [progress.get(agent, -1)] * len(seen)
        if any(have < want for have, want in zip(done, sorted(seen, reverse=True))):
            return True
    return False


def _compare_at_rest(shadows: ReaderShadows, conv: str, parent: Path, result: Any, state_dir: Path, snapshot: Snapshot, facts: Optional[AgentFacts] = None) -> None:
    progress = index_read.file_progress(state_dir, conv)
    if progress is None or "main" not in progress:
        shadows.skip(CONSUMER, SKIP_UNINDEXED)
        return
    why = _at_rest(progress, parent, snapshot, index_read.file_copies(state_dir, conv))
    if why is not None:
        shadows.skip(CONSUMER, why)
        return
    rows = index_read.thread_rows(state_dir, conv, include_inherited=True, now=model.parse_time(result.as_of), facts=facts or AgentFacts())
    if rows is None:
        shadows.skip(CONSUMER, SKIP_UNINDEXED)
    elif parent.stat().st_size != snapshot.parent_size:
        shadows.skip(CONSUMER, SKIP_MOVED)
    else:
        facts = agent_facts(parent, result)
        if facts is None:
            shadows.skip(CONSUMER, SKIP_FILES)
            return
        calls, unparented = facts
        compare(shadows, conv, result, rows, calls, unparented, agent_files_on_disk(parent))
