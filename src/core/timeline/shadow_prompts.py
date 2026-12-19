
from __future__ import annotations

import difflib
import json
from collections import Counter
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import structlog

from src.core.timeline import index_read, shadow_common
from src.core.timeline import prompts as index_prompts
from src.core.timeline.reader_shadow import FIELD_PRESENT, SHADOWS, Answer, Diff, KnownBugs, ReaderShadows
from src.core.timeline.shadow_reply_proof import lines_of
from src.core.timeline.shadow_spans import SpanError, SpanReader, SpanTooLarge
from src.core.timeline.shadow_worker import WORKER, ShadowWorker

logger = structlog.get_logger(__name__)

CONSUMER: str = "prompt_texts"
FIELD_CHARS: str = "chars"
BUG_TASK_NOTICE, BUG_COMMAND = "task_notice_without_origin", "command_record_missed"
KNOWN = KnownBugs({
    BUG_TASK_NOTICE: "a pre-2.1.111 task notice has no origin key, so is_task_notification misses it and it reads as a typed prompt",
    BUG_COMMAND: "a command or command-output record with list content: is_local_command checks string content only",
})
EXCLUDE_NO_TEXT, EXCLUDE_BEYOND_CAP = "no_text_prompt", "beyond_old_cap"
SKIP_SPAN_CAP, SKIP_SPAN = "span_over_cap", "span_unreadable"
NOT_A_PROMPT: int = -1
OldItem = Tuple[int, str]


def text_class(text: str) -> str:
    from src.core.attention.transcript_records import LOCAL_COMMAND_PREFIXES, TASK_NOTIFICATION_MARKER  # noqa: PLC0415

    head = text.lstrip()
    if head.startswith(TASK_NOTIFICATION_MARKER):
        return BUG_TASK_NOTICE
    return BUG_COMMAND if head.startswith(LOCAL_COMMAND_PREFIXES) else ""


def old_items(texts: Iterable[str]) -> List[OldItem]:
    return [(len(text), text_class(text)) for text in texts]


def rule_length(record: Mapping[str, Any]) -> Optional[int]:
    from src.core.attention.transcript_records import is_interrupt, is_local_command, is_real_user_prompt, record_text  # noqa: PLC0415
    from src.core.session_conversations.prompt_texts import MAX_PROMPT_CHARS  # noqa: PLC0415

    plain = dict(record)
    if not is_real_user_prompt(plain) or is_interrupt(plain) or is_local_command(plain):
        return None
    return len(record_text(plain).strip()[:MAX_PROMPT_CHARS])


Extent = Tuple[int, int]


def timeline_items(rows: Sequence[Mapping[str, Any]], spans: SpanReader, floor: int) -> Tuple[List[int], int, List[Extent]]:
    out: List[Tuple[int, Extent]] = []
    blank = 0
    for row in rows:
        if row["start_off"] < floor:
            continue
        length = rule_length(spans.record(row["start_off"], row["off"]))
        if length == 0:
            blank += 1
        else:
            out.append((NOT_A_PROMPT if length is None else length, (row["start_off"], row["off"])))
    out.reverse()
    return [length for length, _extent in out], blank, [extent for _length, extent in out]


def timeline_lengths(rows: Sequence[Mapping[str, Any]], spans: SpanReader, floor: int) -> Tuple[List[int], int]:
    lengths, blank, _extents = timeline_items(rows, spans, floor)
    return lengths, blank


def index_class(record: Mapping[str, Any]) -> str:
    length = rule_length(record)
    if length is None or length == 0:
        return ""
    text = index_prompts.user_text(record)
    if index_prompts.is_task_notice(record, text):
        return BUG_TASK_NOTICE
    return BUG_COMMAND if text.lstrip().startswith((index_prompts.COMMAND_NAME_PREFIX, index_prompts.LOCAL_OUTPUT_PREFIX)) else ""


def gap_evidence(spans: SpanReader, lo: int, hi: int) -> Counter:
    found: Counter = Counter()
    if hi <= lo:
        return found
    try:
        for _start, _end, line in lines_of(spans, lo, hi):
            if not any(mark in line for mark in _MARKS):
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            kind = index_class(record) if isinstance(record, dict) else ""
            if kind:
                found[kind] += 1
    except SpanError:
        return Counter()
    return found


_MARKS = (b"<task-notification>", b"<command-name>", b"<local-command-stdout>")
Gap = Tuple[int, int]
Evidence = Callable[[int, int], Mapping[str, int]]


def _pair(counter: Dict[str, int], kind: str) -> str:
    counter[kind] = counter.get(kind, 0) + 1
    return f"{kind}{counter[kind]:04d}"


def align(old: Sequence[OldItem], new: Sequence[int], capped: bool) -> Tuple[Answer, Answer, Dict[str, str], int, Dict[str, Gap]]:
    counts = [item[0] for item in old]
    old_answer: Dict[str, Dict[str, int]] = {}
    new_answer: Dict[str, Dict[str, int]] = {}
    classes: Dict[str, str] = {}
    gaps: Dict[str, Gap] = {}
    counter: Dict[str, int] = {}
    first_shared: Optional[int] = None
    new_only: List[Tuple[int, str]] = []
    before = -1
    waiting: List[str] = []

    def take_old(at: int) -> None:
        key = _pair(counter, "o")
        old_answer[key] = {FIELD_CHARS: old[at][0]}
        classes[key] = old[at][1]
        gaps[key] = (before, len(new))
        waiting.append(key)

    def take_new(at: int) -> None:
        key = _pair(counter, "n")
        new_answer[key] = {FIELD_CHARS: new[at]}
        new_only.append((at, key))

    for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(None, counts, list(new), autojunk=False).get_opcodes():
        shared = min(a1 - a0, b1 - b0) if tag != "delete" and tag != "insert" else 0
        for step in range(shared):
            key = _pair(counter, "k")
            old_answer[key], new_answer[key] = {FIELD_CHARS: counts[a0 + step]}, {FIELD_CHARS: new[b0 + step]}
            first_shared = b0 + step if first_shared is None else first_shared
            for waited in waiting:
                gaps[waited] = (gaps[waited][0], b0 + step)
            waiting.clear()
            before = b0 + step
        for at in range(a0 + shared, a1):
            take_old(at)
        for at in range(b0 + shared, b1):
            take_new(at)
    beyond = 0
    if capped and first_shared is not None:
        for at, key in new_only:
            if at < first_shared:
                del new_answer[key]
                beyond += 1
    return old_answer, new_answer, classes, beyond, gaps


def proven_classes(classes: Mapping[str, str], gaps: Mapping[str, Gap], evidence: Optional[Evidence]) -> Dict[str, str]:
    proven: Dict[str, str] = {}
    left: Dict[Gap, Counter] = {}
    for key in sorted(classes):
        kind = classes[key]
        if not kind or evidence is None:
            continue
        counts = left.setdefault(gaps[key], Counter(evidence(*gaps[key])))
        if counts[kind] > 0:
            counts[kind] -= 1
            proven[key] = kind
    return proven


def compare(shadows: ReaderShadows, conv: str, old: Sequence[OldItem], new: Sequence[int], capped: bool, blank: int = 0,
            evidence: Optional[Evidence] = None) -> None:
    shadows.exclude(CONSUMER, EXCLUDE_NO_TEXT, blank)
    old_answer, new_answer, classes, beyond, gaps = align(old, new, capped)
    shadows.exclude(CONSUMER, EXCLUDE_BEYOND_CAP, beyond)
    proven = proven_classes(classes, gaps, evidence)

    def explain(diff: Diff) -> Optional[str]:
        return proven.get(diff.key) if diff.field == FIELD_PRESENT else None

    shadows.observe(CONSUMER, conv, old_answer, new_answer, KNOWN, explain)


def _evidence(spans: SpanReader, extents: Sequence[Extent], floor: int, size: int, before: int, after: int) -> Mapping[str, int]:
    lo = extents[before][1] if before >= 0 else floor
    hi = extents[after][0] if after < len(extents) else size
    return gap_evidence(spans, lo, hi)


def begin(path: Path, *, shadows: ReaderShadows = SHADOWS) -> Optional[int]:
    return shadow_common.begin(shadows, CONSUMER, path.stem, path)


def submit(path: Path, texts: Sequence[str], scanned_from: int, size: Optional[int], *, state_dir: Optional[Path] = None,
           shadows: ReaderShadows = SHADOWS, worker: ShadowWorker = WORKER) -> None:
    if size is None:
        return
    from src.core.session_conversations.prompt_texts import MAX_PROMPTS  # noqa: PLC0415

    items = old_items(texts)
    job = partial(observe, path, items, scanned_from, size, len(items) >= MAX_PROMPTS, state_dir=state_dir, shadows=shadows)
    shadow_common.hand_off(shadows, worker, CONSUMER, job)


def observe(path: Path, old: Sequence[OldItem], scanned_from: int, size: int, capped: bool, *, state_dir: Optional[Path] = None,
            shadows: ReaderShadows = SHADOWS) -> None:
    try:
        if not shadows.enabled():
            return
        state, conv = shadow_common.state_dir_of(state_dir), path.stem
        if not shadow_common.at_rest(shadows, CONSUMER, conv, path, size, state):
            return
        rows = index_read.prompts(state, conv, typed=True, include_inherited=True)
        if rows is None:
            shadows.skip(CONSUMER, shadow_common.SKIP_UNINDEXED)
            return
        rows = [row for row in rows if not row["side"]]
        with SpanReader(path) as spans:
            new, blank, extents = timeline_items(rows, spans, scanned_from)
            if not shadow_common.still_at(path, size):
                shadows.skip(CONSUMER, shadow_common.SKIP_MOVED)
            else:
                compare(shadows, conv, old, new, capped, blank, partial(_evidence, spans, extents, scanned_from, size))
    except SpanTooLarge:
        shadows.skip(CONSUMER, SKIP_SPAN_CAP)
    except SpanError:
        shadows.skip(CONSUMER, SKIP_SPAN)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        logger.error("timeline_prompts_shadow_bug", error=type(exc).__name__, exc_info=True)


def unreadable(path: Path, *, shadows: ReaderShadows = SHADOWS) -> None:
    if shadows.due(CONSUMER, f"{path.stem}:unreadable"):
        shadows.exclude(CONSUMER, shadow_common.EXCLUDE_UNREADABLE)
