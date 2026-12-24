
from __future__ import annotations

import html
import re
from pathlib import Path

from src.plugins.devwidgetlab.drafts import store
from src.plugins.devwidgetlab.errors import DraftInvalid

_NAMES = ("plugin", "config")
_RULE = re.compile(rf"(?<!\w)@(?:{'|'.join(_NAMES)})(?![\w-])", re.IGNORECASE)
_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})\s?|(.))", re.DOTALL)
_LETTER = r"(?:[\w-]|\\(?:[0-9a-fA-F]{1,6}\s?|.))"
_LETTERS = re.compile(rf"{_LETTER}*+", re.DOTALL)
_SPLIT = re.compile(rf"(?<!\w)@({_LETTER}{{0,5}}+)(?=/\*)", re.DOTALL)
_COMMENTS = (re.compile(r"/\*.*?\*/", re.DOTALL), re.compile(r"/\*(?:[^\\*]++|\\.|\*(?!/))*+\*/", re.DOTALL))
_LONGEST = 48
_MOST_SPLITS = 20


def _unescape(text: str) -> str:
    def plain(match: "re.Match[str]") -> str:
        code = int(match[1], 16) if match[1] else None
        return match[2] if code is None else chr(code) if 0 < code <= 0x10FFFF else "\ufffd"
    return _ESCAPE.sub(plain, text)


def _split_rule(text: str) -> str:
    splits = 0
    for start in _SPLIT.finditer(text):
        if not any(name.startswith(_unescape(start[1]).lower()) for name in _NAMES):
            continue
        splits += 1
        if splits > _MOST_SPLITS:
            return f"more than {_MOST_SPLITS} comments right behind an @ sign"
        for comment in _COMMENTS:
            word, at = start[1], start.end()
            while len(word) <= _LONGEST and (found := comment.match(text, at)):
                more = _LETTERS.match(text, found.end())
                word, at = word + more[0], more.end()
            if _unescape(word).lower() in _NAMES:
                return "a comment inside a rule's name"
    return ""


def _wrong(rel: str, text: str) -> str:
    if rel.lower().endswith(".html") and "<style" in text.lower():
        return "a style element"
    try:
        decoded = html.unescape(text)
    except ValueError:
        return "a character code that is far too long"
    for view in (text, decoded):
        if found := _RULE.search(view) or _RULE.search(_unescape(view)):
            return f"a {found[0].lower()} rule"
        if split := _split_rule(view):
            return split
    return ""


def check_text(rel: str, text: str) -> None:
    if what := _wrong(rel, text):
        raise DraftInvalid(f"{rel} has {what}: a draft's styles cannot load a script. remove it and use a plain css file or the tailwind "
                           "classes the app already has")


def check_folder(folder: Path) -> None:
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if rel.parts[0] == store.BUILD_FOLDER or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise DraftInvalid(f"{rel} could not be read, so the draft was not built: {exc.strerror}") from exc
        check_text(str(rel), text)
