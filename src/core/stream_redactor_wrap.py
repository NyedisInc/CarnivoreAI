
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from functools import cached_property
from typing import FrozenSet, List, Optional, Sequence, Tuple

from src.core.message_model_secret_redaction import VENDOR_MARKER_RE

_CRED = r"A-Za-z0-9+/=_.:\-"

BRIDGE_FILL_CHARS: int = 12

_PAD = "[ \t\u00a0|\u2500-\u259f\"'\\\\]"
_LEAD = "[ \t\u00a0|>*\u2192\u2500-\u259f\"'\\\\]"
_BREAK = r"(?:\r*\n|\r+)"
_GUTTER = (
    r"(?:(?:\+|-(?!-))(?=[" + _CRED + r"])|[0-9+/=_.:\-]{1,8}" + _LEAD
    + r"{1,%d})" % BRIDGE_FILL_CHARS
)

_BRIDGE_RE = re.compile(
    r"(?<=[" + _CRED + r"*])" + _PAD + r"{0,%d}" % BRIDGE_FILL_CHARS
    + _BREAK + _LEAD + r"{0,%d}" % BRIDGE_FILL_CHARS
    + r"(?P<gutter>" + _GUTTER + r")?(?=[" + _CRED + r"])"
)

_NEXT_NAME_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])(?:(?i:bearer)(?=[ \t])|"
    r"[A-Za-z0-9_\-]{0,32}?(?i:authorization|cookie|api[_\-]?key|passw|passphrase|token|secret)"
    r"""[A-Za-z0-9_\-]{0,32}["']?[ \t]{0,8}(?::(?=[ \t"']|$)|=(?=[^=\s])))"""
)

_BLANKS: FrozenSet[str] = frozenset(" \t\u00a0|") | frozenset(map(chr, range(0x2500, 0x25A0)))

_ROW_RE = re.compile(
    r"(?:\\[ \t]*)?(?P<brk>(?<!\r)" + _BREAK + r")[ \t\u00a0|>*\u2192\u2500-\u259f]{0,64}(?P<gutter>" + _GUTTER
    + r")?(?=[!-~\u00a1-\u024f])"
)

_BEFORE_VALUE_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])(?:--?[A-Za-z][A-Za-z0-9_\-]{0,40}|(?i:bearer|basic|docker|podman|registry|oras)"
    r"|(?:[\w.]{1,64}\.)?aws_(?:secret_access_key|session_token)|[Pp](?i:assword|asswd|assphrase)[\"']?:)\Z"
)
_WORD_START_RE = re.compile(r"-{1,2}[A-Za-z]|rt_|1//0|https?://")

_PENDING_RE = re.compile(
    r"(?<=[" + _CRED + r"*])" + _PAD + r"{0,%d}" % BRIDGE_FILL_CHARS
    + r"(?:" + _BREAK + r"[^A-Za-z\r\n]{0,%d})?\Z" % (2 * BRIDGE_FILL_CHARS)
)

MARKER_LOOKBACK_CHARS: int = 96


@dataclass(frozen=True)
class Joined:

    text: str
    positions: Sequence[int]
    removed: FrozenSet[int]

    def span(self, offset: int, length: int) -> Tuple[int, int]:
        return self.positions[offset], self.positions[offset + length - 1] + 1

    def index_of(self, source: int) -> int:
        return bisect.bisect_left(self.positions, source)

    def source_end(self, end: int) -> int:
        return self.positions[end - 1] + 1


def unjoined(text: str) -> Joined:
    return Joined(text, range(len(text)), frozenset())


Cut = Tuple[int, int, str]


@dataclass(frozen=True)
class Reading:

    text: str
    only: Sequence[Cut]
    gaps: Sequence[int]

    @cached_property
    def cuts(self) -> List[Cut]:
        taken = {at for start, end, _ in self.only for at in range(start, end + 1)}
        return sorted([*self.only, *[(gap, gap, " ") for gap in self.gaps if gap not in taken]])

    @cached_property
    def _pieces(self) -> Tuple[List[int], List[int]]:
        starts, sources = [0], [0]
        for start, end, fill in self.cuts:
            starts.append(starts[-1] + start - sources[-1] + len(fill))
            sources.append(end)
        return starts, sources

    def span(self, offset: int, length: int) -> Tuple[int, int, FrozenSet[int]]:
        starts, sources = self._pieces
        last = offset + length - 1
        lo, hi = bisect.bisect_right(starts, offset) - 1, bisect.bisect_right(starts, last) - 1
        start, end = sources[lo] + offset - starts[lo], sources[hi] + last - starts[hi] + 1
        if lo < len(self.cuts) and start >= self.cuts[lo][0]:
            start = self.cuts[lo][1]
        if hi < len(self.cuts):
            end = min(end, self.cuts[hi][0])
        return start, end, frozenset(at for skipped, to, _ in self.cuts[lo:hi] for at in range(skipped, to))


def spaced(text: str, gaps: Sequence[int]) -> List[str]:
    chars = list(text)
    for gap in gaps:
        chars[gap] = " " + chars[gap]
    return chars


def read(chars: Sequence[str], text: str, cuts: Sequence[Cut], gaps: Sequence[int]) -> Reading:
    kept = list(chars)
    for start, end, fill in cuts:
        kept[start:end + 1] = [fill, *[""] * (end - start - 1), *text[end:end + 1]]
    return Reading("".join(kept), cuts, gaps)


def row_cuts(
    text: str, loose: Sequence[Tuple[int, int]], tight: Sequence[Tuple[int, int]], gaps: Sequence[int],
) -> List[List[Cut]]:
    spaces: List[Cut] = []
    without: List[Cut] = []
    kept: List[Cut] = []
    moves = frozenset(gaps)
    at = floor = opened = 0
    for row in _ROW_RE.finditer(text):
        start, end = row.span()
        if text[end] in "$#%" and (text[end + 1:end + 2] in ("", " ") or end + 1 in moves):
            continue
        gutter = row.start("gutter") if row.start("gutter") >= 0 else end
        while start > floor and text[start - 1] in _BLANKS:
            start -= 1
        while at < len(loose) and loose[at][1] <= row.start("brk"):
            at += 1
        spaces.append((start, gutter, " "))
        glued = at < len(loose) and loose[at][0] <= row.start("brk")
        if glued:
            jump = bisect.bisect_left(gaps, start)
            word = max(opened, start - MARKER_LOOKBACK_CHARS, gaps[jump - 1] if jump else 0)
            glued = _BEFORE_VALUE_RE.search(text[word:start]) is None
        for cuts, bridges, stop in ((without, loose, end), (kept, tight, gutter)):
            if glued and not _WORD_START_RE.match(text, stop):
                cuts.append((max(floor, bridges[at][0]), bridges[at][1], ""))
            else:
                cuts.append((start, stop, " "))
        floor, opened = max(end, without[-1][1]), gutter
    found: List[List[Cut]] = []
    for cuts in (spaces, without, kept):
        if cuts and cuts not in found:
            found.append(cuts)
    return found


def bridge_gaps(
    text: str,
) -> Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]:
    loose: List[Tuple[int, int]] = []
    tight: List[Tuple[int, int]] = []
    for match in _BRIDGE_RE.finditer(text):
        if _NEXT_NAME_RE.match(text, match.end()):
            continue
        loose.append((match.start(), match.end()))
        gutter = match.start("gutter")
        tight.append((match.start(), match.end() if gutter < 0 else gutter))
    return loose, tight


def join(text: str, gaps: List[Tuple[int, int]]) -> Joined:
    if not gaps:
        return unjoined(text)
    pieces: List[Tuple[int, int]] = []
    removed: set = set()
    cursor = 0
    for start, end in gaps:
        pieces.append((cursor, start))
        removed.update(range(start, end))
        cursor = end
    pieces.append((cursor, len(text)))
    return Joined(
        "".join(text[start:end] for start, end in pieces),
        [i for start, end in pieces for i in range(start, end)],
        frozenset(removed),
    )


def pending_bridge(text: str, stop: int) -> Optional[int]:
    match = _PENDING_RE.search(text, max(0, stop - 3 * BRIDGE_FILL_CHARS - 4), stop)
    if match is None or match.start() == stop:
        return None
    return match.start()


def carries_marker(
    text: str, start: int, end: int, bridged: FrozenSet[int] = frozenset(),
) -> bool:
    lo = max(0, start - MARKER_LOOKBACK_CHARS)
    read = "".join(text[q] for q in range(lo, end) if q not in bridged)
    return VENDOR_MARKER_RE.search(read) is not None
