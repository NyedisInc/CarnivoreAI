
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from src.core.timeline.bodies import clean_window, flatten, json_text

MAX_STEP_CHARS: int = 8 * 1024
TARGET_REDACT_CHARS: int = 2048
MAX_TARGET_CHARS: int = 160
KEY_CONTEXT_CHARS: int = 4096
MAX_INPUT_KEYS: int = 24
MAX_KEY_CHARS: int = 60
MAX_NAME_CHARS: int = 120
_FIELD_ORDER: Tuple[str, ...] = (
    "file_path", "notebook_path", "path", "command", "description", "pattern", "url", "query", "old_string", "new_string", "edits", "content",
    "new_source", "subagent_type", "prompt", "offset", "limit", "replace_all", "run_in_background",
)


def field_context(key: str, value: Any) -> str:
    name = str(key)[-KEY_CONTEXT_CHARS:]
    return f'"{name}": "' if isinstance(value, str) else f'"{name}": '


def clean(text: str, cap: int = MAX_STEP_CHARS, context: str = "") -> Tuple[str, bool]:
    _head, shown, cut = clean_window(lambda n: text[:n], len(text), cap, 1, context)
    return shown, cut


def clean_name(name: str) -> str:
    return clean(name, MAX_NAME_CHARS, field_context("name", name))[0]


def one_line(text: str) -> str:
    one = " ".join(text.split())
    return one if len(one) <= MAX_TARGET_CHARS else one[:MAX_TARGET_CHARS - 1] + "\u2026"


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json_text(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _ordered_keys(tool_input: Dict[str, Any]) -> List[str]:
    known = [k for k in _FIELD_ORDER if k in tool_input]
    return (known + [k for k in tool_input if k not in known])[:MAX_INPUT_KEYS]


def _unique(label: str, taken: Dict[str, str]) -> str:
    if label not in taken:
        return label
    n = 2
    while f"{label[:MAX_KEY_CHARS - 6]} ({n})" in taken:
        n += 1
    return f"{label[:MAX_KEY_CHARS - 6]} ({n})"


def compact_input(tool_input: Any) -> Tuple[Dict[str, str], bool, int]:
    fields = tool_input if isinstance(tool_input, dict) else {"input": tool_input}
    keys = _ordered_keys(fields)
    texts = {k: _as_text(fields[k]) for k in keys}
    total = sum(len(t) for t in texts.values())
    left, shown, cut = MAX_STEP_CHARS, {}, len(fields) > len(keys)
    for index, key in enumerate(keys):
        share = max(left // (len(keys) - index), 1)
        _head, text, was_cut = clean_window(lambda n, t=texts[key]: t[:n], len(texts[key]), share, 1, field_context(key, fields[key]))
        label, key_cut = clean(str(key), MAX_KEY_CHARS)
        shown[_unique(label, shown)], cut, left = text, cut or was_cut or key_cut, left - len(text)
    return shown, cut, total


def result_text(content: Any) -> Tuple[str, bool, int]:
    whole = flatten(content)
    text, cut = clean(whole)
    return text, cut, len(whole)
