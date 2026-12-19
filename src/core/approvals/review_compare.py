
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from src.core.approvals.extract import Dialog, squash
from src.core.approvals.review_read import NOT_ANSWERED

_REVIEW_COMPARE_CHARS: int = 80

_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


def unquote_json_runs(shown: str) -> str:
    def decode(m: "re.Match[str]") -> str:
        try:
            return json.loads(m.group(0))
        except ValueError:
            return m.group(0)
    return _QUOTED.sub(decode, shown)


def review_matches(shown: str, want: str, multi: bool) -> bool:
    unquoted = unquote_json_runs(shown)
    return _review_equal(shown, want, multi) or (unquoted != shown and _review_equal(unquoted, want, multi))


def _review_equal(shown: str, want: str, multi: bool) -> bool:
    s, w = squash(shown), squash(want)
    if s == w or (len(w) > _REVIEW_COMPARE_CHARS and s[:_REVIEW_COMPARE_CHARS] == w[:_REVIEW_COMPARE_CHARS]):
        return True
    if not multi:
        return False
    items = [squash(i) for i in want.split(", ") if i.strip()]
    return len(s.replace(",", "")) == len("".join(items).replace(",", "")) and all(i in s for i in items)


_COMMA = ", "
_ELLIPSIS = "…"
_HOLD = "\x00"


@dataclass(frozen=True)
class Pick:

    label: str
    reach: str = ""
    rivals: Tuple[str, ...] = ()

    def accepts(self, item: str) -> bool:
        shown, label = squash(item), squash(self.label)
        if shown == label:
            return True
        if label.endswith(_ELLIPSIS):
            stem = label[:-1]
            rivals = [squash(r) for r in self.rivals]
            return shown.startswith(stem) and not any(r.startswith(stem) or f",{r}" in shown for r in rivals)
        return shown.startswith(label) and squash(self.reach).startswith(shown)


def split_items(shown: str) -> List[str]:
    held = _QUOTED.sub(lambda m: m.group(0).replace(_COMMA, _HOLD), shown)
    out = []
    for part in held.split(_COMMA):
        item = part.replace(_HOLD, _COMMA).strip()
        out.append(unquote_json_runs(item) if _QUOTED.fullmatch(item) else item)
    return [i for i in out if i]


MAX_REVIEW_ITEMS: int = 10


def _cover(picks: Sequence[Pick], items: List[str]) -> bool:
    seen: set = set()

    def place(k: int, taken: int) -> bool:
        if k == len(picks):
            return taken == (1 << len(items)) - 1
        if (k, taken) in seen:
            return False
        seen.add((k, taken))
        for start in range(len(items)):
            for end in range(start + 1, len(items) + 1):
                mask = ((1 << (end - start)) - 1) << start
                if taken & mask:
                    break
                if picks[k].accepts(_COMMA.join(items[start:end])) and place(k + 1, taken | mask):
                    return True
        return False

    return place(0, 0)


def shows_picks(shown: str, picks: Sequence[Pick], multi: bool) -> bool:
    if not multi:
        return len(picks) == 1 and any(picks[0].accepts(s) for s in {shown, unquote_json_runs(shown)})
    items = split_items(shown)
    if not items or not picks or len(items) > MAX_REVIEW_ITEMS or len(picks) > MAX_REVIEW_ITEMS:
        return False
    return _cover(picks, items)


def _shows(shown: str, picks: Sequence[Pick], typed: Optional[str], multi: bool) -> bool:
    return review_matches(shown, typed, False) if typed is not None else shows_picks(shown, picks, multi)


def review_agrees(answered: Dialog, picks: Sequence[Pick], typed: Optional[str], pairs: List[Tuple[str, str]]) -> bool:
    tabs, multi = answered.tabs, answered.multi_select
    now = (answered.question_index or len(tabs)) - 1
    if not tabs or now < 0 or now >= len(tabs):
        return len(pairs) == 1 and _shows(pairs[0][1], picks, typed, multi)
    if len(pairs) != len(tabs):
        return False
    for i, (tab, (header, line)) in enumerate(zip(tabs, pairs)):
        if squash(header) != squash(tab.title):
            return False
        if (i == now or tab.answered) and squash(line) in ("", squash(NOT_ANSWERED)):
            return False
    return _shows(pairs[now][1], picks, typed, multi)
