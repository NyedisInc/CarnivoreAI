
from __future__ import annotations

import json
import unicodedata
from typing import List, Sequence

from src.plugins.save.offload.eligibility import SessionVerdict
from src.plugins.sdk.approval_bounds import SUMMARY_MAX, fit_text, one_line

TITLE_MAX: int = 40
SHORT_ID: int = 8
UNTITLED = "untitled session"
_UNITS = ("bytes", "KB", "MB", "GB", "TB")
_STEP = 1024.0
_MARKS = ("Mn", "Mc", "Me")
_NO_BASE = ("\"", "\\")


class CardTooLong(ValueError):

    def __init__(self, count: int, fits: int) -> None:
        super().__init__(f"these {count} sessions cannot all be named on the approval card ({SUMMARY_MAX} characters); only the first {fits} fit, so use a smaller stage (max_sessions {fits} or less) "
                         f"or name fewer session_uuids")
        self.count, self.fits = count, fits


def human_size(size: int) -> str:
    value, unit = float(size), 0
    while value >= _STEP and unit < len(_UNITS) - 1:
        value, unit = value / _STEP, unit + 1
    return f"{int(value)} bytes" if unit == 0 else f"{value:.1f} {_UNITS[unit]}"


def _readable(text: str) -> str:
    flat = one_line("".join(" " if unicodedata.category(c) == "Cf" else c for c in unicodedata.normalize("NFC", text)))
    kept: List[str] = []
    for char in flat:
        if unicodedata.category(char) in _MARKS and (not kept or kept[-1] in _NO_BASE or unicodedata.category(kept[-1]).startswith("Z")):
            continue
        kept.append(char)
    return "".join(kept)


def label(verdict: SessionVerdict) -> str:
    title = fit_text(_readable(verdict.title or ""), TITLE_MAX) or UNTITLED
    return f"{json.dumps(title, ensure_ascii=False)} [{verdict.session_uuid[:SHORT_ID]}]"


def _has_agy(verdict: SessionVerdict) -> bool:
    return any(c.family == "agy" for c in verdict.moving)


def _entry(verdict: SessionVerdict) -> str:
    notes = (["current conversation stays"] if verdict.keeps else []) + (["also held by other sessions"] if verdict.shared else []) + (["antigravity"] if _has_agy(verdict) else [])
    return f"{label(verdict)} {human_size(verdict.bytes)}" + (f" ({', '.join(notes)})" if notes else "")


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def distinct_bytes(verdicts: Sequence[SessionVerdict]) -> int:
    return sum({c.conversation_id: c.bytes for v in verdicts for c in v.moving}.values())


def sentence(verdicts: Sequence[SessionVerdict]) -> str:
    head = f"offload exactly {_plural(len(verdicts), 'session')} ({human_size(distinct_bytes(verdicts))} in all), one at a time, in this order and no others: "
    tail = (". Only the conversations counted here move; a running session's current one stays. They leave " + ("Claude's folder and, for the ones marked antigravity, Antigravity's folder" if any(_has_agy(v) for v in verdicts) else "Claude's folder") + " (checked against the backup vault first, held 7 days, restorable). "
            "Each is checked again right before it moves: one that changed or is no longer eligible is skipped whole, never replaced; it stops at the first failure")
    parts: List[str] = [_entry(v) for v in verdicts]
    out = head + " | ".join(parts) + tail
    if len(out) > SUMMARY_MAX:
        raise CardTooLong(len(verdicts), _fits(head + tail, parts))
    return out


def _fits(frame: str, parts: Sequence[str]) -> int:
    used, fits = len(frame), 0
    for part in parts:
        used += len(part) + (3 if fits else 0)
        if used > SUMMARY_MAX:
            break
        fits += 1
    return fits
