
from __future__ import annotations

import hashlib
import re
import sys
import unicodedata
from typing import Iterable, List

from src.core.attention.login_screen import PASTE_LINE
from src.core.timers.redact import redact

MAX_BLOCK_LINES: int = 24
MAX_SKELETON_CHARS: int = 2000

MAX_UI_LINE_CHARS: int = 72

INPUT_PLACEHOLDER: str = "<input>"

BLOCK_BREAK_BLANKS: int = 2

_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_URL = re.compile(r"\b[a-z][a-z0-9+.\-]*://\S+", re.I)
_PATH = re.compile(r"(?<![\w/])(?:~|\.{1,2})?(?:/[\w.@+~\-]+){2,}/?|(?<![\w/])~/[\w.@+~\-]+")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_TOKEN = re.compile(r"\b(?=[\w\-]*\d)[A-Za-z0-9_\-]{20,}\b|\b[0-9a-f]{12,}\b|\b[A-Za-z0-9_\-]{32,}\b")
_CODE = re.compile(r"\b[A-Z]{3,}(?:-[A-Z]{3,})+\b")
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_SPACES = re.compile(r"\s+")
_ONE_TOKEN = re.compile(r"^\s*\S+\s*$")
WRAP_URL_MIN_CHARS: int = 20
_COMPOSER = re.compile(r"^(\s*[│┃|]?\s*)([❯›>])(?!\s*\d+[.)])\s*(.*?)\s*[│┃|]?\s*$")


_BOX_EDGE_CHARS = " │┃|"

_MASKS = ((_EMAIL, "<email>"), (_URL, "<url>"), (_PATH, "<path>"), (_UUID, "<id>"), (_TOKEN, "<id>"), (_CODE, "<code>"), (_NUMBER, "<n>"))

_ONLY_PLACEHOLDERS = re.compile(r"^(?:<(?:email|url|path|id|code|n|input)>\s*)+$")
_OPTION = re.compile(r"^\s*(?:[❯›>▶►*•\-]\s*)?(?:<n>|\d+)[.):]\s|^\s*[❯›>▶►]\s*\S|^\s*[\[(][ xX*•o]?[\])]\s|^\s*[●○◉◯]\s|\([a-zA-Z]\)\s*$")
_ACTION_WORDS = frozenset("""yes no allow deny approve reject proceed cancel skip continue accept trust quit always never confirm exit retry open
copy ok okay don't do""".split())
_FOOTER = re.compile(r"\b(?:esc|escape|enter|return|tab|ctrl|shift|alt|cmd|space)\b|[↑↓←→⏎]|\bpress\b|\bto (?:cancel|confirm|select|continue|navigate|exit|submit|toggle|copy|go back|quit|dismiss)\b", re.I)
_TITLE_STARTERS = frozenset("""allow apply approve accept add bypass choose confirm continue create delete disable do does edit enable enter exit fetch
grant how install login log make move open overwrite paste pick press proceed quit read remove replace restart resume review run save select set sign
switch trust update use welcome what which where write""".split())
_HEADINGS = frozenset("login welcome settings help permissions permission confirm approval notice warning error".split())
_FOOTER_WORDS = frozenset("""esc escape enter return tab ctrl shift alt cmd space press to cancel confirm select continue navigate exit submit
toggle copy go back quit dismiss""".split())
SCREEN_VOCABULARY = frozenset("""a all always apply below browser c change changes code codex command deny didn't feedback file for here if
in login model navigate once open option or paste prefer prompted propose reject run session sign suggest the this url use welcome which
with write you your is it of on and not""".split()) | _ACTION_WORDS | _TITLE_STARTERS | _HEADINGS | _FOOTER_WORDS
KNOWN_PLACEHOLDERS = ("email", "url", "path", "id", "code", "n", "w", "input")


def _is_letter_like(char: str) -> bool:
    if char.isalnum() or char == "_":
        return False
    category = unicodedata.category(char)
    if category[0] == "M":
        return True
    return category == "So" and ("LETTER" in unicodedata.name(char, "") or "CIRCLED" in unicodedata.name(char, ""))


def _word_run_class() -> str:
    extra = [chr(code) for code in range(0x80, min(sys.maxunicode, 0x1FFFF) + 1) if _is_letter_like(chr(code))]
    return "[\\w" + "".join(re.escape(char) for char in extra) + "]+"


_WORD_RUN = _word_run_class()

_TOKEN_OR_PLACEHOLDER = re.compile(r"<(?:%s)>|%s(?:['\u2019]%s)*" % ("|".join(KNOWN_PLACEHOLDERS), _WORD_RUN, _WORD_RUN))
_HOTKEY_BEFORE = re.compile(r"[(\[]$")
_HOTKEY_AFTER = re.compile(r"^(?:[)\]]| to )")
WORD_PLACEHOLDER: str = "<w>"
MAX_TITLE_WORDS: int = 10


def is_dialog_line(line: str) -> bool:
    if _ONLY_PLACEHOLDERS.match(line) or _COMPOSER.match(line) or _OPTION.search(line) or _FOOTER.search(line):
        return True
    words = line.lower().replace("(", " ").split()
    if not words:
        return False
    if words[0].strip(",.!?") in _ACTION_WORDS and len(words) <= MAX_TITLE_WORDS:
        return True
    if line.lower() in _HEADINGS:
        return True
    value = line.split(": ", 1)[1] if ": " in line else ""
    if value and not _ONLY_PLACEHOLDERS.match(value.strip()):
        return False
    return words[0] in _TITLE_STARTERS and len(words) <= MAX_TITLE_WORDS


def shape_line(line: str) -> str:
    for pattern, placeholder in _MASKS:
        line = pattern.sub(placeholder, line)
    return _SPACES.sub(" ", line).strip(_BOX_EDGE_CHARS)


def _keeps(token: str, before: str, after: str) -> bool:
    core = token.replace("\u2019", "'").lower()
    if len(core) == 1:
        return core == "a" or bool(core.isascii() and core.isalpha() and _HOTKEY_BEFORE.search(before) and _HOTKEY_AFTER.match(after))
    return core in SCREEN_VOCABULARY


def mask_words(line: str) -> str:
    def judge(found: "re.Match[str]") -> str:
        token = found.group(0)
        if token.startswith("<"):
            return token
        if _keeps(token, line[:found.start()], line[found.end():]):
            return token
        return WORD_PLACEHOLDER

    return _TOKEN_OR_PLACEHOLDER.sub(judge, line)


def _masked_dialog_lines(shaped_lines: "Iterable[str]") -> List[str]:
    masked = (mask_words(shaped) for shaped in shaped_lines if shaped)
    return [line for line in masked if is_dialog_line(line)]


def _join_lines(lines: List[str]) -> str:
    kept: List[str] = []
    used = 0
    for line in lines:
        used += len(line) + (1 if kept else 0)
        if used > MAX_SKELETON_CHARS:
            break
        kept.append(line)
    return "\n".join(kept)


def clean_skeleton(skeleton: str) -> str:
    return _join_lines(_masked_dialog_lines(shape_line(line) for line in skeleton.splitlines()))


def last_block(text: str) -> List[str]:
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    block: List[str] = []
    blanks = 0
    for line in reversed(lines):
        blanks = blanks + 1 if not line else 0
        if blanks >= BLOCK_BREAK_BLANKS or len(block) >= MAX_BLOCK_LINES:
            break
        block.append(line)
    block.reverse()
    while block and not block[0]:
        block.pop(0)
    return block


def skeleton_of(text: str) -> str:
    out: List[str] = []
    after_url = after_paste = False
    for line in redact("\n".join(last_block(text))).splitlines():
        if line.strip() and _ONE_TOKEN.match(line) and _COMPOSER.match(line) is None and (after_url or after_paste):
            line = "<input>" if after_paste else "<url>"
            out.append(line)
            continue
        urls = _URL.findall(line)
        after_url = bool(urls) and len(urls[-1]) >= WRAP_URL_MIN_CHARS and line.rstrip().endswith(urls[-1]) or (after_url and not line.strip())
        if PASTE_LINE.match(line):
            after_paste = True
        elif line.strip() and _COMPOSER.match(line) is None:
            after_paste = False
        composer = _COMPOSER.match(line)
        if composer is not None:
            line = composer.group(2) + (" " + INPUT_PLACEHOLDER if composer.group(3) else "")
        line = shape_line(line)
        if line and len(line) <= MAX_UI_LINE_CHARS:
            out.extend(_masked_dialog_lines([line]))
    return _join_lines(out)


def skeleton_hash(skeleton: str) -> str:
    return hashlib.sha256(skeleton.encode("utf-8")).hexdigest()[:16]
