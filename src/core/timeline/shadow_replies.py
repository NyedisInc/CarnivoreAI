
from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import structlog

from src.core.timeline import index_read, shadow_common, shadow_reply_proof
from src.core.timeline.extract import VIA_DURATION, VIA_STOP_HOOK
from src.core.timeline.reader_shadow import SHADOWS, Diff, KnownBugs, ReaderShadows
from src.core.timeline.shadow_spans import SpanError, SpanReader, SpanTooLarge
from src.core.timeline.shadow_worker import WORKER, ShadowWorker

logger = structlog.get_logger(__name__)

CONSUMER: str = "swarm_reply_mirror"
BUG_CROSSED, BUG_UNSEEN, BUG_TEXT_LESS, GAP_API_ERROR = "crossed_turn_end", "turn_end_unseen", "text_less_end_record", "api_error_answer"
KNOWN = KnownBugs(
    {BUG_CROSSED: "a stop-hook or duration end with no stop reason: the old reader walks into the next turn and answers with its reply",
     BUG_UNSEEN: "the same turn with no later turn end yet: the old reader never sees it end, so it stays open until the mirror's expiry",
     BUG_TEXT_LESS: "an end-stop assistant record with no text (a thinking-only message) inside the turn: the old reader answers with it, so the real text after it is lost"},
    {GAP_API_ERROR: "an API-error turn: the old reader posts the error text as the answer; the index keeps no reply for it"})
EXCLUDE_BEYOND_WINDOW, EXCLUDE_SEARCH_CAPPED, EXCLUDE_ANON = "beyond_old_window", "prompt_search_capped", "anonymous_message_id"
SKIP_SPAN_CAP, SKIP_SPAN = "span_over_cap", "span_unreadable"
MAX_CANDIDATES: int = 400
NOT_THE_REPLY: int = -1
FIELD_COMPLETE, FIELD_ANSWER, FIELD_CHARS = "complete", "answer", "chars"
ANSWER_KEY = "answer:"
END_INTERRUPTED = "interrupted"
HOOK_VIAS = (VIA_DURATION, VIA_STOP_HOOK)
Matcher = Callable[[str, Any], bool]


class OldTurn(NamedTuple):

    found: bool
    complete: bool = False
    answer: Optional[str] = None
    chars: int = 0
    unreadable: bool = False


def old_turns(turns: Sequence[Any], broken: Sequence[bool]) -> List[OldTurn]:
    out: List[OldTurn] = []
    for turn, failed in zip(turns, broken):
        if failed:
            out.append(OldTurn(False, unreadable=True))
        elif turn is None:
            out.append(OldTurn(False))
        else:
            key = str(turn.key)
            out.append(OldTurn(True, bool(turn.complete), key[len(ANSWER_KEY):] if turn.complete and key.startswith(ANSWER_KEY) else None,
                               len(turn.text) if turn.complete and turn.text else 0))
    return out


def answer_chars(spans: SpanReader, row: Mapping[str, Any]) -> int:
    texts: List[str] = []
    seen = False
    for line in spans.line(row["reply_start"], row["reply_off"]).splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        message = record.get("message") if isinstance(record, dict) else None
        if not isinstance(message, dict) or record.get("type") != "assistant" or record.get("isSidechain") or message.get("id") != row["reply_msg"]:
            continue
        seen = True
        content = message.get("content")
        texts += [str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text"] if isinstance(content, list) else []
    return len("\n\n".join(t for t in texts if t.strip()).strip()) if seen else NOT_THE_REPLY


def find_row(rows: Sequence[Mapping[str, Any]], matches: Matcher, spans: SpanReader) -> Tuple[Optional[Mapping[str, Any]], bool]:
    from src.core.swarm import reply_turns  # noqa: PLC0415

    for row in rows[:MAX_CANDIDATES]:
        record = spans.record(row["start_off"], row["off"])
        text = reply_turns.prompt_text(record)
        if text is not None and matches(text, reply_turns._stamp(record)):  # noqa: SLF001
            return row, False
    return None, len(rows) > MAX_CANDIDATES or len(rows) >= index_read.MAX_CALL_ROWS


class Context(NamedTuple):

    crossed: bool = False
    unseen: bool = False
    api_error: bool = False
    text_less: bool = False


def _inside_turn(spans: SpanReader, row: Mapping[str, Any], message_id: Optional[str]) -> bool:
    if not message_id or row["turn_end_off"] is None or row["turn_end_off"] - row["turn_start"] > shadow_reply_proof.MAX_PROOF_BYTES:
        return False
    try:
        return f'"id":"{message_id}"'.encode() in spans.line(row["turn_start"], row["turn_end_off"])
    except SpanError:
        return False


def _hook_closed(spans: SpanReader, row: Mapping[str, Any]) -> bool:
    return row["ended_off"] is not None and row["end_via"] in HOOK_VIAS and shadow_reply_proof.end_line_is_hook_end(spans, row)


def _context(row: Mapping[str, Any], old: OldTurn, rows: Sequence[Mapping[str, Any]], answer: Optional[str], spans: SpanReader,
             chars: int, size: int) -> Context:
    ended = row["ended_off"] is not None
    differs = old.found and old.complete and (old.answer != answer or not ended)
    hook_closed = ended and row["reply_final"] is not True and _hook_closed(spans, row)
    no_final = row["reply_final"] is not True
    unended_in_file = not ended and not shadow_reply_proof.span_shows_hook_end(spans, row)
    crossed = bool(differs and no_final and (unended_in_file or hook_closed)
                   and shadow_reply_proof.crossing_proved(spans, row, [other for other in rows if other["turn"] > row["turn"]], size, old.answer))
    unseen = bool(row["reply_final"] is False and old.found and not old.complete and hook_closed)
    api_error = bool(ended and row["end_kind"] == "error" and old.found and old.answer is not None and old.answer != answer)
    text_less = bool(old.found and old.complete and old.chars == 0 and old.answer is not None and old.answer != answer and row["reply_final"] is True
                     and chars > 0 and not crossed and _inside_turn(spans, row, old.answer))
    return Context(crossed, unseen, api_error and not text_less, text_less)


def timeline_turn(row: Mapping[str, Any], old: OldTurn, rows: Sequence[Mapping[str, Any]], spans: SpanReader, size: int) -> Tuple[Dict[str, Any], Context]:
    complete = row["ended_off"] is not None
    answer = row["reply_msg"] if complete and row["end_kind"] != END_INTERRUPTED else None
    chars = answer_chars(spans, row) if complete and answer else 0
    return {FIELD_COMPLETE: complete, FIELD_ANSWER: answer, FIELD_CHARS: chars}, _context(row, old, rows, answer, spans, chars, size)


def compare(shadows: ReaderShadows, conv: str, olds: Sequence[OldTurn], rows: Sequence[Mapping[str, Any]], matchers: Sequence[Matcher], spans: SpanReader,
            size: int) -> None:
    from src.core.swarm import reply_turns  # noqa: PLC0415

    old_answer: Dict[str, Dict[str, Any]] = {}
    new_answer: Dict[str, Dict[str, Any]] = {}
    contexts: Dict[str, Context] = {}
    for at, (old, matches) in enumerate(zip(olds, matchers)):
        key = f"m{at}"
        if old.unreadable:
            shadows.exclude(CONSUMER, shadow_common.EXCLUDE_UNREADABLE)
            continue
        row, capped = find_row(rows, matches, spans)
        if row is None and capped:
            shadows.exclude(CONSUMER, EXCLUDE_SEARCH_CAPPED)
            continue
        if row is not None and row["reply_anon"]:
            shadows.exclude(CONSUMER, EXCLUDE_ANON)
            continue
        if row is not None and not old.found and size - row["start_off"] > reply_turns.WINDOWS[-1]:
            shadows.exclude(CONSUMER, EXCLUDE_BEYOND_WINDOW)
            continue
        if old.found:
            old_answer[key] = {FIELD_COMPLETE: old.complete, FIELD_ANSWER: old.answer, FIELD_CHARS: old.chars}
        if row is not None:
            new_answer[key], contexts[key] = timeline_turn(row, old, rows, spans, size)

    def explain(diff: Diff) -> Optional[str]:
        context = contexts.get(diff.key, Context())
        if context.api_error:
            return GAP_API_ERROR
        if context.text_less:
            return BUG_TEXT_LESS
        if context.unseen:
            return BUG_UNSEEN
        return BUG_CROSSED if context.crossed else None

    shadows.observe(CONSUMER, conv, old_answer, new_answer, KNOWN, explain)


def begin(path: Path, *, shadows: ReaderShadows = SHADOWS) -> Optional[int]:
    return shadow_common.begin(shadows, CONSUMER, path.stem, path)


def submit(path: Path, turns: Sequence[Any], broken: Sequence[bool], matchers: Sequence[Matcher], size: Optional[int], *,
           state_dir: Optional[Path] = None, shadows: ReaderShadows = SHADOWS, worker: ShadowWorker = WORKER) -> None:
    if size is None or not turns:
        return
    job = partial(observe, path, old_turns(turns, broken), list(matchers), size, state_dir=state_dir, shadows=shadows)
    shadow_common.hand_off(shadows, worker, CONSUMER, job)


def observe(path: Path, olds: Sequence[OldTurn], matchers: Sequence[Matcher], size: int, *, state_dir: Optional[Path] = None,
            shadows: ReaderShadows = SHADOWS) -> None:
    try:
        if not shadows.enabled():
            return
        state, conv = shadow_common.state_dir_of(state_dir), path.stem
        if not shadow_common.at_rest(shadows, CONSUMER, conv, path, size, state):
            return
        rows = index_read.prompt_turns(state, conv, include_inherited=True)
        if rows is None:
            shadows.skip(CONSUMER, shadow_common.SKIP_UNINDEXED)
            return
        with SpanReader(path) as spans:
            if shadow_common.still_at(path, size):
                compare(shadows, conv, olds, rows, matchers, spans, size)
            else:
                shadows.skip(CONSUMER, shadow_common.SKIP_MOVED)
    except SpanTooLarge:
        shadows.skip(CONSUMER, SKIP_SPAN_CAP)
    except SpanError:
        shadows.skip(CONSUMER, SKIP_SPAN)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        logger.error("timeline_replies_shadow_bug", error=type(exc).__name__, exc_info=True)
