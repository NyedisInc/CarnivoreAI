
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

from src.core.message_model_secret_redaction import (
    SPAN_MARKER_RE,
    STAND_IN_BODY,
)
from src.core.message_model_secrets import (
    ALL_DETECTORS,
    DETECTOR_API_KEY_HEADER,
    DETECTOR_ASSIGNED_CREDENTIAL,
    DETECTOR_BEARER_TOKEN,
    DETECTOR_HIGH_ENTROPY_ASSIGNMENT,
    DETECTOR_MINISIGN_SECRET_KEY,
    DETECTOR_PEM_PRIVATE_KEY,
    SecretFinding,
)
from src.core.stream_redactor_ansi import REDACTION_CHAR
from src.core.stream_redactor_wrap import (
    Cut,
    Joined,
    bridge_gaps,
    join,
    pending_bridge,
    read,
    row_cuts,
    spaced,
    unjoined,
)
from src.core.secret_scanning import redaction_only

SPACED_DETECTORS: Dict[str, Tuple[str, ...]] = {
    DETECTOR_BEARER_TOKEN: ("bearer",),
    DETECTOR_API_KEY_HEADER: ("x-api-key", "upstream-key"),
    redaction_only.DETECTOR_BASIC_AUTH: ("basic",),
    redaction_only.DETECTOR_COOKIE_HEADER: ("cookie",),
    redaction_only.DETECTOR_PASSWORD_FIELD: ("passw", "passphrase"),
    redaction_only.DETECTOR_COMMAND_PASSWORD: redaction_only.COMMAND_HINTS,
    redaction_only.DETECTOR_PROVIDER_API_KEY: ("rt_",),
    redaction_only.DETECTOR_GOOGLE_OAUTH_TOKEN: ("1//0",),
    redaction_only.DETECTOR_TELEGRAM_BOT_TOKEN: tuple(f"{digit}:" for digit in range(10)),
    DETECTOR_ASSIGNED_CREDENTIAL: ("secret=", "token=", "password=", "passwd=", "key=", "credential=", "credentials="),
    DETECTOR_HIGH_ENTROPY_ASSIGNMENT: ("token", "secret", "key", "passw"),
}

ROW_DETECTORS: FrozenSet[str] = frozenset((
    DETECTOR_BEARER_TOKEN, DETECTOR_API_KEY_HEADER, redaction_only.DETECTOR_BASIC_AUTH, redaction_only.DETECTOR_COOKIE_HEADER,
    redaction_only.DETECTOR_PASSWORD_FIELD, redaction_only.DETECTOR_COMMAND_PASSWORD, redaction_only.DETECTOR_PROVIDER_API_KEY,
    redaction_only.DETECTOR_GOOGLE_OAUTH_TOKEN,
))

REGION_DETECTORS: Tuple[str, ...] = (
    DETECTOR_PEM_PRIVATE_KEY,
    DETECTOR_MINISIGN_SECRET_KEY,
)


_OPENERS: Tuple[str, ...] = ("-----BEGIN", "untrusted comment")
_OPENER_RE = re.compile("-----BEGIN|untrusted ?comment")


def _key_openers(views: List[Joined], original: str) -> FrozenSet[int]:
    kept: set = set()
    for view in views:
        for match in _OPENER_RE.finditer(view.text):
            kept.update(view.positions[match.start():match.end()])
        for opener in _OPENERS:
            size = next((n for n in range(len(opener) - 1, 0, -1) if view.text.endswith(opener[:n])), 0)
            if not size:
                continue
            first = view.positions[len(view.text) - size]
            if opener[0] == "-" or not (first and original[first - 1].isalnum()):
                kept.update(view.positions[len(view.text) - size:])
    return frozenset(kept)


def bridged_detectors(
    detectors: Optional[Tuple[str, ...]],
) -> Tuple[str, ...]:
    return tuple(
        name for name in (ALL_DETECTORS if detectors is None else detectors)
        if name != DETECTOR_HIGH_ENTROPY_ASSIGNMENT
    )


CONTEXT_CHARS: int = 1024


@dataclass(frozen=True)
class _StarredSpan:

    marker: str
    positions: Tuple[int, ...]
    waiting: int = 0


def _stand_in(
    full: str, starred_spans: Tuple[_StarredSpan, ...],
) -> Tuple[str, List[Tuple[int, int, FrozenSet[int]]]]:
    if not starred_spans:
        return full, []
    chars = list(full)
    ranges: List[Tuple[int, int, FrozenSet[int]]] = []
    for span in starred_spans:
        first_waiting = len(span.positions) - span.waiting
        at: List[int] = []
        for index, position in enumerate(span.positions):
            if not 0 <= position < len(chars):
                continue
            at.append(position)
            if chars[position] != REDACTION_CHAR:
                continue
            if index < len(span.marker):
                chars[position] = span.marker[index]
            elif index >= first_waiting:
                chars[position] = "0"
            else:
                chars[position] = STAND_IN_BODY[
                    (index - len(span.marker)) % len(STAND_IN_BODY)]
        if at:
            ranges.append((at[0], at[-1] + 1,
                           frozenset(range(at[0], at[-1] + 1)) - frozenset(at)))
    return "".join(chars), ranges


@dataclass(frozen=True)
class _Detected:

    findings: List[SecretFinding]
    spans: List[Tuple[int, int, FrozenSet[int]]]
    regions: List[Tuple[str, int, int]]
    joined: List[Joined]


def _detect(
    text: str,
    original: str,
    lead: int,
    scan: Callable[[str, bool, Optional[Tuple[str, ...]]], List[SecretFinding]],
    gaps: Sequence[int] = (),
) -> _Detected:
    loose_gaps, tight_gaps = bridge_gaps(text)
    plain_reading = unjoined(text)
    loose = join(text, loose_gaps) if loose_gaps else plain_reading
    views = [plain_reading]
    if loose_gaps:
        views.append(loose)
        if tight_gaps != loose_gaps:
            views.append(join(text, tight_gaps))

    openers = _key_openers(views, original)
    counted: List[SecretFinding] = []
    seen: List[Tuple[int, int]] = []
    spans: List[Tuple[int, int, FrozenSet[int]]] = []
    regions: List[Tuple[str, int, int]] = []

    def note(detector: str, start: int, end: int, digest: str) -> None:
        at = bisect.bisect_left(seen, (end,))
        if at and seen[at - 1][1] > start:
            return
        seen.insert(at, (start, end))
        if original[start] != REDACTION_CHAR:
            counted.append(SecretFinding(detector, start, end - start, digest))

    for view in views:
        for hit in scan(view.text, view is not plain_reading, None):
            start, end = view.span(hit.offset, hit.length)
            if hit.detector in REGION_DETECTORS:
                if view is not plain_reading or not loose_gaps:
                    regions.append((hit.detector, start, end))
                    note(hit.detector, start, end, hit.value_sha256)
                continue
            if end <= lead:
                continue
            spans.append((start, end, view.removed | openers))
            note(hit.detector, start, end, hit.value_sha256)
    lowered = "\n".join(view.text for view in views[1:] or views).lower()
    names = tuple(name for name, hints in SPACED_DETECTORS.items() if any(hint in lowered for hint in hints))
    gaps = [gap for gap in gaps if 0 < gap < len(text) and not (text[gap - 1].isspace() or text[gap].isspace())] if names else []
    readings: List[Tuple[Sequence[Cut], bool, Tuple[str, ...]]] = []
    if gaps:
        bridges = [[], loose_gaps, tight_gaps][:len(views)]
        readings += [([(*bridge, "") for bridge in glued], bool(glued), names) for glued in bridges]
    by_row = tuple(name for name in names if name in ROW_DETECTORS)
    if by_row:
        readings += [(cuts, True, by_row) for cuts in row_cuts(text, loose_gaps, tight_gaps, gaps)]
    chars = spaced(text, gaps) if readings else []
    for cuts, bridged, wanted in readings:
        reading = read(chars, text, cuts, gaps)
        for hit in scan(reading.text, bridged, wanted):
            start, end, left_out = reading.span(hit.offset, hit.length)
            if end > lead:
                spans.append((start, end, left_out | openers))
                note(hit.detector, start, end, hit.value_sha256)
    return _Detected(counted, spans, regions, views[1:] or views)


def _token_shape(token: str) -> str:
    shape = [
        "." if char == "." else STAND_IN_BODY[at % len(STAND_IN_BODY)]
        for at, char in enumerate(token)
    ]
    for opener in re.finditer(r"(?:\A|(?<=\.))eyJ|\ASG", token):
        shape[opener.start():opener.end()] = opener.group()
    return "".join(shape)


def _carry_spans(
    text: str,
    spans: List[Tuple[int, int, FrozenSet[int]]],
    shift: int,
) -> Tuple[_StarredSpan, ...]:
    waiting = pending_bridge(text, len(text))
    carried: List[_StarredSpan] = []
    taken: List[Tuple[int, int]] = []
    for start, end, skip in sorted(spans, key=lambda span: span[0] - span[1]):
        if end + shift <= 0:
            continue
        if any(start < t_end and t_start < end for t_start, t_end in taken):
            continue
        taken.append((start, end))
        positions = [q for q in range(start, end) if q not in skip]
        head = "".join(text[q] for q in positions[:32])
        marker = SPAN_MARKER_RE.match(head)
        if head.startswith(("eyJ", "SG.")):
            stand_in = _token_shape("".join(text[q] for q in positions))
        else:
            stand_in = marker.group() if marker else ""
        carried.append(_StarredSpan(
            stand_in,
            tuple(q + shift for q in positions),
            0 if waiting is None else sum(1 for q in positions if q >= waiting),
        ))
    return tuple(carried)
