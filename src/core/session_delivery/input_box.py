
from __future__ import annotations

import re
import unicodedata
from typing import List, Optional, Sequence, Tuple

from src.core.attention.pane_prompt_box import is_rule_line

_SGR = re.compile(r"\x1b\[([0-9;]*)m")
_CSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_DIM_ON = "2"
_DIM_OFF = frozenset({"0", "22", ""})
_REVERSE_ON, _REVERSE_OFF = "7", "27"
_PROMPT_MARKER = "❯"
_PLACEHOLDER = re.compile(r"\[Pasted text #\d+(?: \+(\d+) lines?)?\]")
_IMAGE_PLACEHOLDER = r"\[Image#\d+\]"
_IMAGE_PATH = re.compile(r"\S+\.(?:png|jpe?g|gif|webp)", re.IGNORECASE)
_WHOLE_IMAGE_PATH = re.compile(r"[^\n]+\.(?:png|jpe?g|gif|webp)", re.IGNORECASE)
_SHELL_MARKER = "!"
_SCROLL_MARK = re.compile(r"↑\s*\d+\s*more")
COLLAPSE_CHARS: int = 800
COLLAPSE_BREAKS: int = 3
FAMILY_CLAUDE: str = "claude"
FAMILY_CODEX: str = "codex"


def family_for(agent_type: Optional[str]) -> Optional[str]:
    label = (agent_type or "").strip().lower()
    if label == FAMILY_CODEX:
        return FAMILY_CODEX
    return FAMILY_CLAUDE if label in ("", FAMILY_CLAUDE) else None


def guards_box(family: Optional[str]) -> bool:
    return family == FAMILY_CLAUDE


def strip_escapes(text: str) -> str:
    return _CSI.sub("", _SGR.sub("", text))


def _drop_dim(line: str) -> str:
    runs: List[Tuple[str, bool, bool]] = []
    dim = reverse = False
    cursor = 0
    for match in _SGR.finditer(line):
        if match.start() > cursor:
            runs.append((line[cursor:match.start()], dim, reverse))
        dim, reverse = _attributes_after(match.group(1).split(";"), dim, reverse)
        cursor = match.end()
    if cursor < len(line):
        runs.append((line[cursor:], dim, reverse))
    kept: List[str] = []
    for index, (text, is_dim, is_reverse) in enumerate(runs):
        hint_cursor = is_reverse and len(text) == 1 and index + 1 < len(runs) and runs[index + 1][1]
        if not is_dim and not hint_cursor:
            kept.append(text)
    return _CSI.sub("", "".join(kept))


def _attributes_after(params: Sequence[str], dim: bool, reverse: bool) -> Tuple[bool, bool]:
    index = 0
    while index < len(params):
        param = params[index]
        if param in ("38", "48", "58"):
            kind = params[index + 1] if index + 1 < len(params) else ""
            index += 3 if kind == "5" else 5 if kind == "2" else 1
            continue
        if param == _DIM_ON:
            dim = True
        elif param == _REVERSE_ON:
            reverse = True
        elif param == _REVERSE_OFF:
            reverse = False
        elif param in _DIM_OFF:
            dim = False
            reverse = reverse and param == "22"
        index += 1
    return dim, reverse


def _is_edge_rule(line: str) -> bool:
    return is_rule_line(line) and line.startswith("─")


def _is_first_box_row(line: str) -> bool:
    first = line.strip()
    return first.startswith(_PROMPT_MARKER) or (first.startswith(_SHELL_MARKER) and (len(first) == 1 or first[1].isspace()))


def _closing_rule(lines: Sequence[str], rules: Sequence[int], top: int) -> int:
    for index in rules:
        if index > top and _is_edge_rule(lines[index]):
            return index
    return rules[-1]


def _box_rules(lines: Sequence[str]) -> List[int]:
    every = [i for i, line in enumerate(lines) if is_rule_line(line)]
    edges = [i for i in every if _is_edge_rule(lines[i])]
    return edges or every


def box_span(lines: Sequence[str]) -> Optional[Tuple[int, int]]:
    rules = _box_rules(lines)
    if len(rules) < 2:
        return None
    for top in reversed(rules[:-1]):
        if top + 1 < len(lines) and _is_first_box_row(lines[top + 1]):
            return top, _closing_rule(lines, rules, top)
    return rules[-2], rules[-1]


def box_text(capture: str) -> Optional[str]:
    lines = [_drop_dim(raw) for raw in capture.split("\n")]
    scrolled = _scrolled_rows(lines)
    if scrolled is not None:
        return scrolled
    span = box_span(lines)
    if span is None:
        return None
    text = "\n".join(lines[span[0] + 1:span[1]]).strip()
    return text[len(_PROMPT_MARKER):].strip() if text.startswith(_PROMPT_MARKER) else text


def _scrolled_rows(lines: Sequence[str]) -> Optional[str]:
    rules = _box_rules(lines)
    top = next((i for i in reversed(rules[-3:]) if _SCROLL_MARK.search(lines[i])), None)
    if top is None:
        return None
    end = _closing_rule(lines, rules, top) if rules[-1] > top else len(lines)
    rows = lines[top + 1:end]
    if not rows or rows[0].strip().startswith(_PROMPT_MARKER):
        return None
    text = "\n".join(rows).strip()
    return text or None


def scrolled_view(capture: str) -> Optional[str]:
    return _scrolled_rows([_drop_dim(raw) for raw in capture.split("\n")])


def open_bottom_view(capture: str) -> Optional[str]:
    lines = [_drop_dim(raw) for raw in capture.split("\n")]
    rules = _box_rules(lines)
    if len(rules) != 1 or rules[0] + 1 >= len(lines) or not lines[rules[0] + 1].strip().startswith(_PROMPT_MARKER):
        return None
    text = "\n".join(lines[rules[0] + 1:]).strip()[len(_PROMPT_MARKER):].strip()
    return text or None


def draft_in_box(capture: str) -> bool:
    lines = [_drop_dim(raw) for raw in capture.split("\n")]
    if _scrolled_rows(lines) is not None:
        return True
    span = box_span(lines)
    if span is None:
        return False
    if shell_mode_box(capture):
        return True
    return lines[span[0] + 1].strip().startswith(_PROMPT_MARKER) and bool(box_text(capture))


def shell_mode_box(capture: str) -> bool:
    lines = [_drop_dim(raw) for raw in capture.split("\n")]
    span = box_span(lines)
    if span is None:
        return False
    first = lines[span[0] + 1].strip()
    return first.startswith(_SHELL_MARKER) and (len(first) == 1 or first[1].isspace())


MIN_CLIPPED_CHARS: int = 16


def clipped_tail(capture: str) -> Optional[str]:
    lines = [_drop_dim(raw) for raw in capture.split("\n")]
    rules = _box_rules(lines)
    if len(rules) != 1 or rules[0] == 0:
        return None
    rows = lines[:rules[0]]
    if any(not row.strip() for row in rows):
        return None
    return "\n".join(rows).strip()


def tail_of_body(tail: Optional[str], body: str) -> bool:
    if tail is None:
        return False
    key = _squash(tail)
    return len(key) >= MIN_CLIPPED_CHARS and _squash(body).endswith(key)


def clipped_holds_body(tail: Optional[str], body: str) -> bool:
    if tail is None:
        return False
    key, end = _squash(tail), _squash(body)[-MIN_CLIPPED_CHARS:]
    return len(key) >= MIN_CLIPPED_CHARS and len(end) == MIN_CLIPPED_CHARS and end in key


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _squash(text: str) -> str:
    composed = unicodedata.normalize("NFC", text)
    return "".join("".join(ch for ch in composed if unicodedata.category(ch) != "Cf").split())


def _line_breaks(body: str) -> int:
    doubled = body.replace("\r\n", "\n\n")
    return doubled.count("\n") + doubled.count("\r")


def collapses(body: str) -> bool:
    return len(body) > COLLAPSE_CHARS or _line_breaks(body) >= COLLAPSE_BREAKS


def _placeholder_matches(box: str, body: str) -> bool:
    match = _PLACEHOLDER.fullmatch(_collapse(box))
    if match is None:
        return False
    breaks = _line_breaks(body)
    if match.group(1) is not None:
        return breaks >= 1 and match.group(1) == str(breaks)
    return breaks == 0 and len(body) > COLLAPSE_CHARS


def _image_forms_match(box: str, body: str) -> bool:
    whole = body.strip().strip("\"'")
    if _WHOLE_IMAGE_PATH.fullmatch(whole) and re.fullmatch(_IMAGE_PLACEHOLDER, _squash(box)):
        return True
    paths = list(_IMAGE_PATH.finditer(body))
    if not paths:
        return False
    parts, cursor = [], 0
    for found in paths:
        parts.append(re.escape(_squash(body[cursor:found.start()])))
        parts.append("(?:" + _IMAGE_PLACEHOLDER + "|" + re.escape(_squash(found.group())) + ")")
        cursor = found.end()
    parts.append(re.escape(_squash(body[cursor:])))
    return re.fullmatch("".join(parts), _squash(box)) is not None


def box_equals_body(box: Optional[str], body: str) -> bool:
    if box is None:
        return False
    return _squash(box) == _squash(body) or _placeholder_matches(box, body) or _image_forms_match(box, body)


def box_holds_body(box: Optional[str], body: str) -> bool:
    if box is None:
        return False
    if box_equals_body(box, body):
        return True
    if _squash(body) and _squash(body) in _squash(box):
        return True
    return (collapses(body) or _line_breaks(body) >= 1) and _PLACEHOLDER.search(_collapse(box)) is not None
