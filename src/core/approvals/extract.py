
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple

from src.core.approvals import ask_signs, live_dialog
from src.core.approvals.bounds import CUT_HEAD, clip_body
from src.core.attention.key_hints import hint_regex
from src.core.attention import ask_footer
from src.core.attention.login_screen import detect_login_code_screen
from src.core.screens.catalog import FEED_INBOX, READER_DIALOG_EXTRACT, register as register_screen
from src.core.timers.redact import redact

FAMILY_CLAUDE = "claude"
FAMILY_CODEX = "codex"
FAMILY_CUSTOM = "custom"

KIND_ASK = "ask_user_question"
KIND_PLAN = "plan_approval"
KIND_TRUST = "folder_trust"
KIND_PERMISSION = "permission"
KIND_CODEX = "codex_approval"
KIND_OTHER = "other"
KIND_UNREADABLE = "unreadable"

DIALOG_SCREENS: Tuple[Tuple[str, str, str], ...] = (
    (KIND_ASK, KIND_ASK, FAMILY_CLAUDE), (KIND_PLAN, KIND_PLAN, FAMILY_CLAUDE), (KIND_TRUST, "trust", FAMILY_CLAUDE),
    (KIND_PERMISSION, KIND_PERMISSION, FAMILY_CLAUDE), (KIND_CODEX, KIND_CODEX, FAMILY_CODEX),
)
NON_SCREEN_KINDS: Tuple[str, ...] = (KIND_OTHER, KIND_UNREADABLE)
for _kind, _screen, _family in DIALOG_SCREENS:
    register_screen(_screen, family=_family, reader=READER_DIALOG_EXTRACT, feed=FEED_INBOX)

ROLE_OPTION = "option"
ROLE_OTHER = "other"
ROLE_CHAT = "chat"
ROLE_SUBMIT = "submit"

BODY_MAX_BYTES: int = 32 * 1024

_QUESTION_SCAN_LINES: int = 15
_DESCRIPTION_LINE = re.compile(r"^ {3,}\S")

DIALOG_SCROLLBACK_LINES: int = _QUESTION_SCAN_LINES + 5

_CLAUDE_FOOTER: Pattern[str] = hint_regex(
    r"^\s*(?:(?:Tab to amend|ctrl[+-][^·•|\n]{0,79}[^·•|\s])\s*[·•|]\s*)*"
    r"(?:Esc to cancel|ctrl[+-]g to edit in Vim)(?:\s*[·•|,-].*)?\s*$", re.M)
_CODEX_FOOTER: Pattern[str] = re.compile(
    r"^\s*(?:Press enter to (?:confirm or esc to cancel|continue)"
    r"|enter to submit \| esc to cancel)\s*$", re.M | re.I)
_RULE: Pattern[str] = re.compile(r"^\s*[─━-]{10,}\s*$")
_DIALOG_RULE: Pattern[str] = re.compile(r"^[─━]{10,}\s*$")
_CARD_TOP: Pattern[str] = re.compile(r"^[─━▔]{10,}\s*$")
_CODEX_HEADER: Pattern[str] = re.compile(r"^\s+(?:Would you like to (?:run the|make the|grant these|send input to)|Do you want to approve network) ")
ANY_RULE: Pattern[str] = re.compile(r"^\s*[─━╌╍╎╏┄┅┈┉-]{10,}\s*$")
_ROW: Pattern[str] = re.compile(r"^(\s*)([❯›>])?\s*(?:(\d+)\.\s+)?(?:\[([^\]])\]\s+)?(\S.*?)\s*$")
_NUMBERED: Pattern[str] = re.compile(r"^\s*(?:[❯›>]\s*)?\d+\.\s+\S")
_KEY_HINT: Pattern[str] = re.compile(r"\s+\((?:[a-z]|esc)\)$")
_KEY_HINT_SQUASHED: Pattern[str] = re.compile(r"\((?:[a-z]|esc)\)$")
_QUOTE_BAR: Pattern[str] = re.compile(r"^\s*│\s?")
_WS: Pattern[str] = re.compile(r"\s+")
_AUTODENY_CLOCK: Pattern[str] = re.compile(r"(automatically[A-Za-z]{2,12}thisrequestin)\d+:\d{2}")
_ANSI: Pattern[str] = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_BORDER: Pattern[str] = re.compile("[\u2500-\u259f]")
_BODY_SCAN_LINES: int = 400
_FINGERPRINT_KEY_CHARS: int = 32
_FOOTER_WRAP_LINES: int = 3
_HEADER: Pattern[str] = re.compile(r"[☐☒✔←→]")
_PREVIEW_TOP: Pattern[str] = re.compile(r"\S\s{2,}([┌╭])[─━]")


@dataclass(frozen=True)
class Row:

    label: str
    role: str
    checked: Optional[bool] = None
    key: str = ""
    description: str = ""


@dataclass(frozen=True)
class Tab:

    title: str
    answered: bool


@dataclass(frozen=True)
class Dialog:

    family: str
    kind: str
    question: str
    body: str
    rows: Tuple[Row, ...]
    cursor: Optional[int]
    multi_select: bool
    fingerprint: str
    tabs: Tuple[Tab, ...] = ()
    question_index: Optional[int] = None
    startup_kind: Optional[str] = None

    @property
    def options(self) -> Tuple[str, ...]:
        return tuple(r.label for r in self.rows if r.role == ROLE_OPTION)

    @property
    def has_other(self) -> bool:
        return any(r.role == ROLE_OTHER for r in self.rows)

    def label_matches(self, label: str, role: str = ROLE_OPTION) -> List[int]:
        want = squash(label)
        same = [i for i, r in enumerate(self.rows) if r.role == role and squash(r.label) == want]
        return same or [i for i, r in enumerate(self.rows) if r.role == role and want and r.key.startswith(want)]

    def index_of(self, label: str, role: str = ROLE_OPTION) -> Optional[int]:
        found = self.label_matches(label, role)
        return found[0] if len(found) == 1 else None

    def index_of_role(self, role: str) -> Optional[int]:
        for i, r in enumerate(self.rows):
            if r.role == role:
                return i
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "family": self.family, "kind": self.kind, "question": self.question,
            "body": self.body, "options": list(self.options),
            "rows": [{"label": r.label, "role": r.role, "checked": r.checked, "description": r.description}
                     for r in self.rows],
            "cursor": self.cursor, "multi_select": self.multi_select,
            "has_other": self.has_other, "fingerprint": self.fingerprint,
            "question_index": self.question_index, "question_total": len(self.tabs) or None,
            "tabs": [{"title": t.title, "answered": t.answered} for t in self.tabs],
            "startup_kind": self.startup_kind,
        }


def squash(text: str) -> str:
    return _WS.sub("", text)


def normalize_body(lines: List[str]) -> str:
    return squash(_BORDER.sub("", _ANSI.sub("", "\n".join(lines))))


def fingerprint_for(family: str, kind: str, question: str, labels: List[str], body: str = "") -> str:
    parts = [family, kind, question, *labels]
    if body:
        parts.append("body:" + body)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _dialog_top(lines: List[str], q_at: int, rule: Pattern[str] = _DIALOG_RULE) -> Optional[int]:
    for i in range(q_at - 1, max(0, q_at - _BODY_SCAN_LINES) - 1, -1):
        if rule.match(lines[i]):
            return i + 1
    return None


def _codex_top(lines: List[str], first: int) -> Tuple[int, Optional[int]]:
    top, header = first, None
    while top > 0 and first - top < _BODY_SCAN_LINES and not lines[top - 1][:1].strip():
        top -= 1
        if _CODEX_HEADER.match(lines[top]):
            header = top
    return top, header


def _substance(lines: List[str], q_at: int, first: int, ask: bool) -> str:
    if ask:
        return ""
    top = _dialog_top(lines, q_at)
    if top is None:
        lo = max(0, q_at - _BODY_SCAN_LINES)
        top = next((i + 1 for i in range(q_at - 1, lo - 1, -1) if _RULE.match(lines[i])), q_at)
    return _AUTODENY_CLOCK.sub(r"\1", normalize_body([_FIELD_HEADER.sub("", ln.strip()) for ln in lines[top:first] if not ANY_RULE.match(ln)]))


_NOT_FOOTER_TAIL: Pattern[str] = re.compile(r"^\s*(?:[─━╌╍┄┅┈┉│❯⏺⎿`]|\d+\.\s)")


def _wrapped_tail_end(lines: List[str], end: int) -> int:
    stop = min(len(lines), end + _FOOTER_WRAP_LINES)
    while end + 1 < stop and lines[end + 1].strip() and not _NOT_FOOTER_TAIL.match(lines[end + 1]):
        end += 1
    return end


def _footer_index(lines: List[str], fam: str) -> Tuple[Optional[int], Optional[str], int]:
    pats = (("codex", _CODEX_FOOTER),) if fam == FAMILY_CODEX else (("ask", None), ("claude", _CLAUDE_FOOTER))
    best: Tuple[Optional[int], Optional[str], int] = (None, None, -1)
    covered = 0
    for i in range(len(lines)):
        if i < covered:
            continue
        for tag, pat in pats:
            for span in range(1, _FOOTER_WRAP_LINES + 1):
                chunk = lines[i:i + span]
                if len(chunk) < span or not all(ln.strip() for ln in chunk):
                    break
                hit = (ask_footer.is_ask_footer(lines, i, span) if pat is None
                       else pat.match(" ".join(ln.strip() for ln in chunk)))
                if hit:
                    if best[0] is None or i >= best[0]:
                        end = _wrapped_tail_end(lines, i + span - 1) if tag == "claude" else i + span - 1
                        best, covered = (i, tag, end), end + 1
                    break
            if covered > i:
                break
    return best


def _without_preview(lines: List[str]) -> List[str]:
    col = next((m.start(1) for m in (_PREVIEW_TOP.search(ln) for ln in lines) if m), None)
    return lines if col is None else [ln[:col].rstrip() for ln in lines]


def _parse_rows(lines: List[str], first: int, end: int) -> Tuple[List[Row], Optional[int]]:
    built: List[Tuple[str, str, Optional[bool], List[str]]] = []
    cursor: Optional[int] = None
    label_col = 0
    number_col = 0
    last_number = 0
    for line in _without_preview(lines[first:end]):
        if not line.strip() or _RULE.match(line):
            continue
        m = _ROW.match(line)
        if not m:
            continue
        indent, glyph, number, box, text = m.groups()
        text_col = line.index(text, len(indent))
        if number is not None and built and (int(number) != last_number + 1 or m.start(3) >= label_col):
            number, text = None, line.strip()
            text_col = label_col
        if number is None and text_col >= label_col and built:
            built[-1][3].append(text)
            continue
        if number is None and number_col < text_col < label_col and built and built[-1][2] is None:
            label, role, checked, parts = built[-1]
            built[-1] = (f"{label} {_KEY_HINT.sub('', text)}", role, checked, [f"{parts[0]} {text}", *parts[1:]])
            continue
        if number is not None:
            label_col, number_col = text_col, m.start(3)
            last_number = int(number)
        label = _KEY_HINT.sub("", text)
        low = label.lower()
        if low.startswith("chat about this"):
            role = ROLE_CHAT
        elif number is None:
            role = ROLE_SUBMIT
        elif low.startswith("type something"):
            role = ROLE_OTHER
        else:
            role = ROLE_OPTION
        checked = None if box is None else box.strip() != ""
        if glyph:
            cursor = len(built)
        built.append((label, role, checked, [text]))
    rows = [Row(label, role, checked, _KEY_HINT_SQUASHED.sub("", squash("".join(parts))), " ".join(parts[1:]))
            for label, role, checked, parts in built]
    return rows, cursor


_FIELD_HEADER: Pattern[str] = re.compile(r"^Field \d+/\d+(?:\s*\(\d+ required unanswered\))?\s*(?=\S|$)")


def _question(lines: List[str], first: int, ask: bool) -> Tuple[str, int]:
    text, top = _question_raw(lines, first, ask)
    return _FIELD_HEADER.sub("", text), top


def _question_raw(lines: List[str], first: int, ask: bool) -> Tuple[str, int]:
    lo = max(0, first - _QUESTION_SCAN_LINES)
    if not ask:
        for i in range(first - 1, lo - 1, -1):
            if lines[i].rstrip().endswith("?"):
                indent, top = len(lines[i]) - len(lines[i].lstrip()), i
                while (top - 1 >= lo and lines[top - 1].strip() and not _RULE.match(lines[top - 1])
                       and not _QUOTE_BAR.match(lines[top - 1])
                       and len(lines[top - 1]) - len(lines[top - 1].lstrip()) == indent):
                    top -= 1
                return " ".join(ln.strip() for ln in lines[top:i + 1]), top
    block: List[str] = []
    i = first - 1
    while i >= lo and not lines[i].strip():
        i -= 1
    while i >= lo and lines[i].strip() and not _RULE.match(lines[i]) and not _HEADER.search(lines[i]):
        block.insert(0, _QUOTE_BAR.sub("", lines[i]).strip())
        i -= 1
    return " ".join(block), i + 1


_TAB_STRIP: Pattern[str] = re.compile(r"^\s*←\s.*→\s*$")
_TAB: Pattern[str] = re.compile(r"([☐☒✔☑✓])\s+(\S.*?)\s*$")
_TAB_STRIP_341: Pattern[str] = re.compile(r"^\s*Ask\s{2,}(\S.*?)\s*$")
_TAB_341: Pattern[str] = re.compile(r"^(\S.*?)(?:\s+([✔✓☒☑]))?$")
_TAB_SUBMIT: str = "submit"
_ANSWERED_GLYPHS: str = "☒☑✓✔"


def _tab_strip(lines: List[str], q_at: int, ticked: bool = False) -> Tuple[Tuple[Tab, ...], Optional[int]]:
    at = next((i for i in range(q_at - 1, max(-1, q_at - 4), -1) if lines[i].strip()), None)
    if at is None:
        return (), None
    strip = lines[at]
    top = at
    while not _TAB_STRIP_341.match(strip) and not strip.lstrip().startswith("←") and top > 0 and at - top < 2 and lines[top - 1].strip():
        top -= 1
        strip = f"{lines[top].rstrip()}  {strip.lstrip()}"
    tabs: List[Tab] = []
    new_strip = _TAB_STRIP_341.match(strip)
    if new_strip:
        for chunk in re.split(r"\s{2,}", new_strip.group(1)):
            m = _TAB_341.match(chunk.strip())
            if m and m.group(1).lower() != _TAB_SUBMIT:
                tabs.append(Tab(m.group(1), m.group(2) is not None))
    elif _TAB_STRIP.match(strip):
        for chunk in re.split(r"\s{2,}", strip.strip().strip("←→").strip()):
            m = _TAB.match(chunk.strip())
            if m and m.group(2).strip().lower() != _TAB_SUBMIT:
                tabs.append(Tab(m.group(2).strip(), m.group(1) in _ANSWERED_GLYPHS))
    else:
        return (), None
    if not tabs:
        return (), None
    first_open = next((i + 1 for i, t in enumerate(tabs) if not t.answered), len(tabs) + 1)
    return tuple(tabs), max(1, min(len(tabs), first_open - 1 if ticked else first_open))


def _classify(family: str, tag: str, question: str, keys: List[str], footer: str) -> str:
    q = squash(question).lower()
    joined = "".join(keys).lower()
    if family == FAMILY_CODEX:
        trust = (q.startswith("doyoutrustthecontentsofthisdirectory?") and joined == "yes,continueno,quit"
                 and squash(footer).lower() == "pressentertocontinue")
        return KIND_TRUST if trust else KIND_CODEX
    if tag == "ask":
        return KIND_ASK
    if "readytocode" in q or "keepplanning" in joined or "writtenupaplan" in q:
        return KIND_PLAN
    return KIND_PERMISSION if keys else KIND_OTHER


_TRUST_FOOTER: Pattern[str] = live_dialog.FOOTER
_TRUST_QUESTION: str = "Quick safety check"
_TRUST_LABELS = frozenset({"No, exit", "Yes, I trust this folder"})
_IMPORTS_QUESTION: str = "Allow external CLAUDE.md"
_IMPORTS_LABELS = frozenset({"No, disable external imports", "Yes, allow external imports"})


_CHROME_QUESTION: str = "Claude in Chrome extension detected"
CHROME_DECLINE_LABEL: str = "No, keep browser tools off"
CHROME_ACCEPT_LABEL: str = "Yes, use my browser"
_CHROME_LABELS = frozenset({CHROME_DECLINE_LABEL, CHROME_ACCEPT_LABEL})

DEV_CHANNELS_TITLE: str = "WARNING: Loading development channels"
DEV_CHANNELS_ACCEPT: str = "I am using this for local development"
_DEV_CHANNELS_LABELS = frozenset({DEV_CHANNELS_ACCEPT, "Exit"})


def _claude_footer_choice(lines: List[str], marker: str, labels: frozenset, kind: str,
                          through_rows: bool = False) -> Optional[Dialog]:
    row = re.compile(r"^\s*(?:[❯›>]\s*)?(?:\d+\.\s+)?(?P<label>" + "|".join(re.escape(x) for x in sorted(labels)) + r")\s*$")
    foot = startup_footer_index(lines)
    if foot is None or not live_dialog.is_lowest_on_screen(lines, foot):
        return None
    q_at = next((i for i in range(foot - 1, -1, -1) if marker in lines[i]), None)
    if q_at is None:
        return None
    end_of_rows = next((i + 1 for i in range(foot - 1, q_at, -1) if lines[i].strip()), 0)
    hits = [(i, row.match(lines[i])) for i in range(q_at, foot)]
    hits = [(i, m) for i, m in hits if m][-len(labels):]
    if {m.group("label") for _, m in hits} != labels or [i for i, _ in hits] != list(range(end_of_rows - len(labels), end_of_rows)):
        return None
    first = hits[0][0]
    end = q_at
    while end < first and lines[end].strip():
        end += 1
    question = " ".join(ln.strip() for ln in lines[q_at:end])
    rows = [Row(m.group("label"), ROLE_OPTION, None, squash(m.group("label"))) for _, m in hits]
    cursor = next((n for n, (i, _) in enumerate(hits) if lines[i].lstrip().startswith(("❯", "›", ">"))), None)
    body_from = q_at if through_rows else max(0, q_at - _QUESTION_SCAN_LINES)
    body_lines = [ln.rstrip() for ln in lines[body_from:foot] if ln.strip()]
    body = clip_body(redact("\n".join(body_lines)), BODY_MAX_BYTES)
    substance = normalize_body(lines[max(0, q_at - _QUESTION_SCAN_LINES):first if through_rows else q_at])
    return Dialog(
        family=FAMILY_CLAUDE, kind=kind, question=redact(question), body=body, rows=tuple(rows), cursor=cursor,
        multi_select=False,
        fingerprint=fingerprint_for(FAMILY_CLAUDE, kind, squash(question), [r.key for r in rows], substance),
    )


def _claude_trust(lines: List[str]) -> Optional[Dialog]:
    return _claude_footer_choice(lines, _TRUST_QUESTION, _TRUST_LABELS, KIND_TRUST)


def is_chrome_prompt(dialog: Optional[Dialog]) -> bool:
    return (dialog is not None and dialog.family == FAMILY_CLAUDE and dialog.kind == KIND_OTHER and _CHROME_QUESTION in dialog.question
            and len(dialog.rows) == len(_CHROME_LABELS) and {r.label for r in dialog.rows if r.role == ROLE_OPTION} == _CHROME_LABELS)


def enables_browser_tools(dialog: Dialog) -> bool:
    return (dialog.kind == KIND_OTHER and _CHROME_QUESTION in dialog.question
            and any(r.role == ROLE_OPTION and r.label == CHROME_ACCEPT_LABEL for r in dialog.rows))


def startup_footer_index(lines: List[str]) -> Optional[int]:
    return next((i for i in range(len(lines) - 1, -1, -1) if _TRUST_FOOTER.match(lines[i])), None)


def _claude_footer_dialog(lines: List[str]) -> Optional[Dialog]:
    from src.core.approvals import startup_extract
    from src.core.session_startup_gate import SCREEN_ACCOUNT_COPY, lowest_named_marker

    foot = startup_footer_index(lines)
    if foot is not None and not live_dialog.is_lowest_on_screen(lines, foot):
        return None
    lowest = lowest_named_marker("\n".join(lines))
    if lowest is not None and lowest[0] == SCREEN_ACCOUNT_COPY:
        return startup_extract.decode_startup_choice(lines)
    exact = (_claude_trust(lines) or _claude_footer_choice(lines, _IMPORTS_QUESTION, _IMPORTS_LABELS, KIND_OTHER)
             or _claude_footer_choice(lines, _CHROME_QUESTION, _CHROME_LABELS, KIND_OTHER)
             or _claude_footer_choice(lines, DEV_CHANNELS_TITLE, _DEV_CHANNELS_LABELS, KIND_OTHER, through_rows=True))
    if exact is not None:
        return replace(exact, startup_kind=startup_extract.startup_kind_of(lines))
    return startup_extract.decode_startup_choice(lines)


def _row_number(line: str) -> int:
    return int(re.search(r"\d+", line).group())


def _number_column(line: str) -> int:
    return re.search(r"\d", line).start()


def _number_end_column(line: str) -> int:
    return re.search(r"\d+", line).end()


def _footerless_end(lines: List[str]) -> Optional[int]:
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    tail = " ".join(ln.strip() for ln in lines[max(0, end - 3):end])
    return end if end and tail.endswith("(esc)") else None


def _footerless_ok(tail: List[str], cursor: Optional[int], question: str) -> bool:
    return (cursor is not None and re.match(r"Do you want .*\?$", question) is not None
            and all(not ln.strip() or _DESCRIPTION_LINE.match(ln) for ln in tail))


def extract_dialog(text: str, family: Optional[str]) -> Optional[Dialog]:
    fam = FAMILY_CODEX if family == FAMILY_CODEX else FAMILY_CLAUDE
    if family not in (None, FAMILY_CLAUDE, FAMILY_CODEX):
        from src.core.approvals import cli_trust

        other = cli_trust.decode(text)
        if other is not None:
            return other
    lines = (text or "").splitlines()
    if fam == FAMILY_CLAUDE and detect_login_code_screen(lines):
        return None
    if fam == FAMILY_CLAUDE and "new MCP servers found in this project" in (text or ""):
        from src.core.approvals import mcp_multi

        plural = mcp_multi.decode(lines)
        if plural is not None:
            return plural
    if fam == FAMILY_CLAUDE and "effort" in (text or ""):
        from src.core.approvals import effort_nudge

        nudge = effort_nudge.decode(lines)
        if nudge is not None:
            return nudge
    if fam == FAMILY_CLAUDE:
        from src.core.approvals import held_peer_message

        if held_peer_message.is_owner_screen(lines):
            return held_peer_message.decode(lines)
    if fam == FAMILY_CODEX and "Update available" in (text or ""):
        from src.core.approvals import codex_update_prompt

        update = codex_update_prompt.decode(text)
        if update is not None:
            return update
    foot, tag, foot_end = _footer_index(lines, fam)
    if foot is None and fam == FAMILY_CLAUDE:
        foot, tag = _footerless_end(lines), "claude"
        foot_end = foot
    if foot is None or tag is None:
        return _claude_footer_dialog(lines) if fam == FAMILY_CLAUDE else None
    last = next((i for i in range(foot - 1, -1, -1) if _NUMBERED.match(lines[i])), None)
    if last is None:
        return _claude_footer_dialog(lines) if fam == FAMILY_CLAUDE else None
    first, gap = last, 0
    row_col, row_end = _number_column(lines[last]), _number_end_column(lines[last])
    for i in range(last - 1, -1, -1):
        if _NUMBERED.match(lines[i]):
            if _number_column(lines[i]) > row_col and _number_end_column(lines[i]) > row_end:
                continue
            if _row_number(lines[i]) < _row_number(lines[first]):
                first, gap = i, 0
        elif _DESCRIPTION_LINE.match(lines[i]):
            continue
        else:
            gap += 1
            if gap > 6:
                break
    rows, cursor = _parse_rows(lines, first, foot)
    if not rows:
        return None
    question, q_at = _question(lines, first, tag == "ask")
    if _footer_index(lines, fam)[0] is None and not _footerless_ok(lines[last + 1:foot], cursor, question):
        return _claude_footer_dialog(lines) if fam == FAMILY_CLAUDE else None
    codex_top, header = _codex_top(lines, first) if fam == FAMILY_CODEX else (None, None)
    if header is not None:
        end = next((i for i in range(header, min(header + 4, first)) if lines[i].rstrip().endswith("?")), header)
        question, q_at = " ".join(ln.strip() for ln in lines[header:end + 1] if ln.strip()), header
    top = q_at
    while top > 0 and not _RULE.match(lines[top - 1]) and q_at - top < _QUESTION_SCAN_LINES:
        top -= 1
    keys = [r.key for r in rows]
    if fam == FAMILY_CLAUDE and tag != "ask" and ask_signs.shows_ask_screen(lines, top, last, foot):
        return None
    kind = _classify(fam, tag, question, keys, " ".join(lines[foot:foot_end + 1]))
    live_only = kind == KIND_TRUST or (fam == FAMILY_CLAUDE and (kind == KIND_PERMISSION or tag == "ask"))
    if live_only and not live_dialog.is_lowest_on_screen(lines, foot_end):
        return None
    tabs, qidx = _tab_strip(lines, q_at, any(r.checked for r in rows)) if tag == "ask" else ((), None)
    body_top, head_cut = top, False
    if codex_top is not None:
        body_top, head_cut = min(top, codex_top), codex_top == 0 and kind != KIND_TRUST
    elif tag != "ask":
        ruled = _dialog_top(lines, q_at, _CARD_TOP)
        body_top, head_cut = (0, top > 0) if ruled is None else (ruled, False)
    body_lines = [ln.rstrip() for ln in lines[body_top:foot] if ln.strip() and not ANY_RULE.match(ln)]
    head = CUT_HEAD if head_cut else ""
    body = head + clip_body(redact("\n".join(body_lines)), BODY_MAX_BYTES - len(head))
    step = f"step:{qidx}/{len(tabs)}" if qidx else ""
    return Dialog(
        family=fam, kind=kind, question=redact(question), body=body, rows=tuple(rows), cursor=cursor,
        multi_select=any(r.checked is not None for r in rows),
        fingerprint=fingerprint_for(fam, kind, squash(question), [k[:_FINGERPRINT_KEY_CHARS] for k in keys],
                                    _substance(lines, q_at, first, tag == "ask") or step),
        tabs=tabs, question_index=qidx,
    )


def unreadable_dialog(family: Optional[str]) -> Dialog:
    fam = FAMILY_CODEX if family == FAMILY_CODEX else FAMILY_CLAUDE
    return Dialog(family=fam, kind=KIND_UNREADABLE, question="", body="", rows=(), cursor=None,
                  multi_select=False, fingerprint=fingerprint_for(fam, KIND_UNREADABLE, "", []))


def extract_dialog_scrolled(viewport: str, family: Optional[str],
                            read_scrolled: Callable[[], Optional[str]]) -> Optional[Dialog]:
    dialog = extract_dialog(viewport, family)
    if dialog is None:
        return None
    scrolled = read_scrolled()
    wide = extract_dialog(scrolled, family) if scrolled is not None else None
    return wide if wide is not None else dialog


REVIEW_QUESTION = "Ready to submit your answers?"
REVIEW_TITLE = "Review your answers"
REVIEW_CONFIRM_LABEL = "Submit answers"


def review_rows_start(lines: List[str]) -> Optional[int]:
    title = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip() == REVIEW_TITLE), None)
    if title is None:
        return None
    return next((i for i in range(title, len(lines)) if _NUMBERED.match(lines[i])), None)


def extract_review(text: str) -> Optional[Dialog]:
    lines = (text or "").splitlines()
    at = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip() == REVIEW_QUESTION), None)
    if at is None:
        first_row = review_rows_start(lines)
        at = first_row - 1 if first_row is not None else None
    if at is None:
        return None
    rows, cursor = _parse_rows(lines, at + 1, len(lines))
    if not rows:
        return None
    review = Dialog(
        family=FAMILY_CLAUDE, kind=KIND_ASK, question=REVIEW_QUESTION, body=REVIEW_QUESTION,
        rows=tuple(rows), cursor=cursor, multi_select=False,
        fingerprint=fingerprint_for(FAMILY_CLAUDE, KIND_ASK, squash(REVIEW_QUESTION), [r.key[:_FINGERPRINT_KEY_CHARS] for r in rows]))
    return review if review.index_of(REVIEW_CONFIRM_LABEL) is not None else None
