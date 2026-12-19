
from __future__ import annotations

from collections import deque
from typing import Any, List, Tuple

FOLDABLE_SOURCES = frozenset({"report", "huddle_tell"})
MAX_DIGEST_CHARS = 16000
_TEXT, _SOURCE, _AUTHORITY, _REF, _OWNER_REF = 2, 3, 4, 5, 6


def _foldable(args: Tuple[Any, ...]) -> bool:
    return args[_AUTHORITY] == "data" and args[_SOURCE] in FOLDABLE_SOURCES and not args[_OWNER_REF]


class Digest(str):

    parts: Tuple[Tuple[Any, str], ...] = ()


def digest_text(texts: List[str]) -> str:
    head = (f"{len(texts)} messages arrived while you were busy. Handle them in this one turn: review every report, "
            "and answer the deal request once (deal every card that can start now).")
    return head + "".join(f"\n\n--- {i} of {len(texts)} ---\n{t}" for i, t in enumerate(texts, 1))


def _parts(args: Tuple[Any, ...]) -> Tuple[Tuple[Any, str], ...]:
    text = args[_TEXT]
    return text.parts if isinstance(text, Digest) else ((args[_REF], text),)


def fold(queue: deque) -> int:
    run: List[Tuple[Tuple[Any, ...], float]] = []
    size = 0
    for args, deadline in queue:
        if not _foldable(args) or size + len(args[_TEXT]) > MAX_DIGEST_CHARS:
            break
        run.append((args, deadline))
        size += len(args[_TEXT])
    if len(run) < 2:
        return 0
    parts = [p for args, _ in run for p in _parts(args)]
    last = {ref: i for i, (ref, _) in enumerate(parts) if (ref or "").startswith("deal:")}
    kept = tuple(p for i, p in enumerate(parts) if not (p[0] or "").startswith("deal:") or last[p[0]] == i)
    for _ in run:
        queue.popleft()
    first = run[0][0]
    if len(kept) == 1:
        text: str = kept[0][1]
    else:
        text = Digest(digest_text([t for _, t in kept]))
        text.parts = kept
    queue.appendleft(((*first[:_TEXT], text, *first[_TEXT + 1:]), max(d for _, d in run)))
    return len(run)
