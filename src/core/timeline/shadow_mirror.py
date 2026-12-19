
from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import structlog

from src.core.timeline import index_read, shadow_common
from src.core.timeline.reader_shadow import SHADOWS, Answer, KnownBugs, ReaderShadows
from src.core.timeline.shadow_spans import SpanError, SpanReader, SpanTooLarge
from src.core.timeline.shadow_worker import WORKER, ShadowWorker

logger = structlog.get_logger(__name__)

CONSUMER: str = "native_mirror"
KNOWN = KnownBugs()
EXCLUDE_NOT_MIRRORED = "inbound_not_mirrored"
SKIP_CAPPED, SKIP_SPAN_CAP, SKIP_SPAN = "rows_capped", "span_over_cap", "span_unreadable"
DIRECTION_IN, DIRECTION_OUT = "inbound", "outbound"
OldEvent = Tuple[str, int, int, int, int]


def old_events(found: Sequence[Tuple[str, str, str, str]], refs: Mapping[str, Tuple[int, int, int, int]]) -> List[OldEvent]:
    return [(direction, *refs[key]) for key, direction, _peer, _text in found if key in refs]


def _unique(answer: Dict[str, Dict[str, Any]], key: str, fields: Dict[str, Any]) -> None:
    taken, name = 0, key
    while name in answer:
        taken += 1
        name = f"{key}#{taken}"
    answer[name] = fields


def _is_side(record: Mapping[str, Any]) -> bool:
    return record.get("isSidechain") is True


def old_answer(events: Sequence[OldEvent], spans: SpanReader) -> Dict[str, Dict[str, Any]]:
    answer: Dict[str, Dict[str, Any]] = {}
    for direction, start, length, call_start, call_length in sorted(events, key=lambda e: (e[1] + e[2], e[3])):
        if direction == DIRECTION_OUT:
            fields = {"call_start": call_start, "call_off": call_start + call_length, "res_start": start, "ok": True,
                      "side": _is_side(spans.record(call_start, call_start + call_length))}
            _unique(answer, f"o{start + length}", fields)
        else:
            _unique(answer, f"i{start + length}", {"start": start, "side": _is_side(spans.record(start, start + length))})
    return answer


def mirrored_inbound(line: bytes, start: int) -> bool:
    from src.core.crosstalk import native_mirror  # noqa: PLC0415

    found: List[Tuple[str, str, str, str]] = []
    native_mirror._scan_line(line, start, {}, found, {})  # noqa: SLF001
    return any(direction == DIRECTION_IN for _key, direction, _peer, _text in found)


def timeline_answer(sends: Sequence[Mapping[str, Any]], prompts: Sequence[Mapping[str, Any]], lo: int, hi: int,
                    spans: SpanReader) -> Tuple[Dict[str, Dict[str, Any]], int]:
    answer: Dict[str, Dict[str, Any]] = {}
    for row in sorted(sends, key=lambda r: (r["res_off"] or 0, r["off"])):
        if row["res_off"] is not None and row["success"] is True and row["res_start"] >= lo and row["res_off"] <= hi:
            _unique(answer, f"o{row['res_off']}", {"call_start": row["start_off"], "call_off": row["off"], "res_start": row["res_start"],
                                                  "ok": row["ok"], "side": row["side"]})
    dropped = 0
    for row in sorted(prompts, key=lambda r: r["off"]):
        if row["origin_source"] != "harness" or row["start_off"] < lo or row["off"] > hi:
            continue
        if mirrored_inbound(spans.line(row["start_off"], row["off"]), row["start_off"]):
            _unique(answer, f"i{row['off']}", {"start": row["start_off"], "side": row["side"]})
        else:
            dropped += 1
    return answer, dropped


def compare(shadows: ReaderShadows, conv: str, old: Answer, new: Answer, dropped: int) -> None:
    shadows.exclude(CONSUMER, EXCLUDE_NOT_MIRRORED, dropped)
    shadows.observe(CONSUMER, conv, old, new, KNOWN)


def begin(path: Path, *, shadows: ReaderShadows = SHADOWS) -> Optional[int]:
    return shadow_common.snapshot(shadows, path, CONSUMER)


def submit(path: Path, events: Sequence[OldEvent], lo: int, hi: int, size: Optional[int], *, state_dir: Optional[Path] = None,
           shadows: ReaderShadows = SHADOWS, worker: ShadowWorker = WORKER) -> None:
    if size is None or hi <= lo or not shadow_common.book(shadows, CONSUMER, path.stem):
        return
    job = partial(observe, path, list(events), lo, hi, size, state_dir=state_dir, shadows=shadows)
    shadow_common.hand_off(shadows, worker, CONSUMER, job)


def _capped(rows: Sequence[Mapping[str, Any]], key: str, lo: int) -> bool:
    return len(rows) >= index_read.MAX_CALL_ROWS and rows[-1][key] > lo


def observe(path: Path, events: Sequence[OldEvent], lo: int, hi: int, size: int, *, state_dir: Optional[Path] = None,
            shadows: ReaderShadows = SHADOWS) -> None:
    try:
        if not shadows.enabled():
            return
        state, conv = shadow_common.state_dir_of(state_dir), path.stem
        if not shadow_common.at_rest(shadows, CONSUMER, conv, path, size, state):
            return
        sends = index_read.send_calls(state, conv, include_inherited=True)
        prompts = index_read.prompts(state, conv, origins=["crosstalk"], include_inherited=True)
        if sends is None or prompts is None:
            shadows.skip(CONSUMER, shadow_common.SKIP_UNINDEXED)
        elif _capped(sends, "off", lo) or _capped(prompts, "off", lo):
            shadows.skip(CONSUMER, SKIP_CAPPED)
        else:
            with SpanReader(path) as spans:
                old = old_answer(events, spans)
                new, dropped = timeline_answer(sends, prompts, lo, hi, spans)
            if shadow_common.still_at(path, size):
                compare(shadows, conv, old, new, dropped)
            else:
                shadows.skip(CONSUMER, shadow_common.SKIP_MOVED)
    except SpanTooLarge:
        shadows.skip(CONSUMER, SKIP_SPAN_CAP)
    except SpanError:
        shadows.skip(CONSUMER, SKIP_SPAN)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        logger.error("timeline_mirror_shadow_bug", error=type(exc).__name__, exc_info=True)
