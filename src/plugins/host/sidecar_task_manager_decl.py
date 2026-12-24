
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Tuple

from src.plugins.host import item_records
from src.plugins.host.ui_doc import UiDocError

HOOKS_PERMISSION = "taskmanager.hooks"
GUIDE_SLOT = "taskmanager.guide"
COMMAND_ACTION_SLOT = "taskmanager.command_action"
ITEM_RECORDS_SLOT = item_records.ITEM_RECORDS_SLOT
REVIEW_GUARD_SERVICE = "taskmanager.review_guard.v1"
COMMAND_ACTION_SERVICE = "taskmanager.command_action.v1"
REVIEW_GUARD_METHOD = "check"
COMMAND_ACTION_METHOD = "run"
HOST_CONTRACTS = frozenset({REVIEW_GUARD_SERVICE, COMMAND_ACTION_SERVICE})
_NAMESPACE = "taskmanager."
GUIDE_MAX_BYTES = 16 * 1024
TITLE_MAX = 80
LABEL_MAX = 40
MAX_ACTIONS = 4
MAX_MATCHERS = 8
MATCHER_MAX = 200
MAX_REV = 1_000_000
_GUIDE_KEYS = frozenset({"key", "title", "rev", "core", "file"})
_ACTION_KEYS = frozenset({"id", "label", "starts_with", "contains"})
_WORD = re.compile(r"^[a-z][a-z0-9_-]{1,23}$")
_MD_FILE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*(/[A-Za-z0-9_][A-Za-z0-9_.\-]*)*\.md$")
_DROP = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})


class TaskManagerDeclError(ValueError):
    pass


@dataclass(frozen=True)
class CommandActionDecl:

    id: str
    label: str
    starts_with: Tuple[str, ...] = ()
    contains: Tuple[str, ...] = ()

    def claims(self, text: str) -> bool:
        trimmed = (text or "").strip()
        return any(trimmed.startswith(p) for p in self.starts_with) or any(c in trimmed for c in self.contains)


@dataclass(frozen=True)
class GuideDecl:

    key: str
    title: str
    rev: int
    core: bool
    file: str
    text: str = ""


@dataclass(frozen=True)
class TaskManagerDecl:

    guide: Optional[GuideDecl] = None
    review_guard: bool = False
    command_actions: Tuple[CommandActionDecl, ...] = ()


def clean(value: str, limit: int, *, lines: bool = False) -> str:
    kept = "".join(c for c in value if (lines and c in "\t\n") or unicodedata.category(c) not in _DROP)
    return (kept if lines else " ".join(kept.split()))[:limit]


def _strings(value: Any, where: str, name: str) -> Tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_MATCHERS or len(set(map(str, value))) != len(value):
        raise TaskManagerDeclError(f"{where}: {name} must be a list of at most {MAX_MATCHERS} unique strings")
    out = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or len(item) > MATCHER_MAX or clean(item, MATCHER_MAX) != " ".join(item.split()):
            raise TaskManagerDeclError(f"{where}: a {name} entry is 1 to {MATCHER_MAX} plain characters")
        out.append(item)
    return tuple(out)


def _guide(value: Any, where: str) -> GuideDecl:
    if not isinstance(value, dict) or not {"key", "title", "rev", "file"} <= set(value) <= _GUIDE_KEYS:
        raise TaskManagerDeclError(f"{where}: the {GUIDE_SLOT} entry needs key, title, rev and file, may carry core, and nothing else")
    key, title, rev, file = value["key"], value["title"], value["rev"], value["file"]
    if not isinstance(key, str) or not _WORD.match(key):
        raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} key must match {_WORD.pattern}")
    if not isinstance(title, str) or not clean(title, TITLE_MAX):
        raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} title must be a non-empty string")
    if not isinstance(rev, int) or isinstance(rev, bool) or not 1 <= rev <= MAX_REV:
        raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} rev must be a whole number from 1 to {MAX_REV}")
    if not isinstance(value.get("core", False), bool):
        raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} core must be true or false")
    if not isinstance(file, str) or len(file) > 120 or not _MD_FILE.match(file) or ".." in file.split("/"):
        raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} file must be a relative .md path in the code folder")
    return GuideDecl(key=key, title=clean(title, TITLE_MAX), rev=rev, core=bool(value.get("core", False)), file=file)


def _actions(value: Any, where: str) -> Tuple[CommandActionDecl, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_ACTIONS:
        raise TaskManagerDeclError(f"{where}: {COMMAND_ACTION_SLOT} may hold at most {MAX_ACTIONS}")
    out, seen = [], set()
    for raw in value:
        if not isinstance(raw, dict) or not {"id", "label"} <= set(raw) <= _ACTION_KEYS:
            raise TaskManagerDeclError(f"{where}: a command action needs id and label, may carry starts_with and contains, and nothing else")
        if not isinstance(raw["id"], str) or not _WORD.match(raw["id"]) or raw["id"] in seen:
            raise TaskManagerDeclError(f"{where}: a command action id must be a unique word matching {_WORD.pattern}")
        seen.add(raw["id"])
        if not isinstance(raw["label"], str) or not clean(raw["label"], LABEL_MAX):
            raise TaskManagerDeclError(f"{where}: a command action label must be a non-empty string")
        action = CommandActionDecl(id=raw["id"], label=clean(raw["label"], LABEL_MAX), starts_with=_strings(raw.get("starts_with"), where, "starts_with"),
                                   contains=_strings(raw.get("contains"), where, "contains"))
        if not action.starts_with and not action.contains:
            raise TaskManagerDeclError(f"{where}: a command action must claim commands with starts_with or contains")
        out.append(action)
    return tuple(out)


def _provided(services_provides: Tuple[Mapping[str, Any], ...], where: str) -> frozenset:
    out = set()
    for entry in services_provides:
        name = str(entry.get("name", "")) if isinstance(entry, Mapping) else ""
        if not name.startswith(_NAMESPACE):
            continue
        if name not in HOST_CONTRACTS:
            raise TaskManagerDeclError(f"{where}: {name[:64]} is not a Task Manager contract (only {sorted(HOST_CONTRACTS)})")
        method = REVIEW_GUARD_METHOD if name == REVIEW_GUARD_SERVICE else COMMAND_ACTION_METHOD
        if list(entry.get("methods") or ()) != [method]:
            raise TaskManagerDeclError(f"{where}: {name} answers exactly methods = [{method!r}]")
        out.add(name)
    return frozenset(out)


def parse_task_manager(ui_contribute: Mapping[str, Any], services_provides: Tuple[Mapping[str, Any], ...], permissions: Tuple[str, ...],
                       where: str) -> Optional[TaskManagerDecl]:
    contribute = ui_contribute if isinstance(ui_contribute, Mapping) else {}
    known = (GUIDE_SLOT, COMMAND_ACTION_SLOT, ITEM_RECORDS_SLOT)
    unknown = sorted(str(k) for k in contribute if str(k).startswith(_NAMESPACE) and k not in known)
    if unknown:
        raise TaskManagerDeclError(f"{where}: {unknown[0][:64]} is not a Task Manager slot (only {', '.join(known)})")
    provided = _provided(services_provides, where)
    records = ITEM_RECORDS_SLOT in contribute
    if records:
        entries = contribute[ITEM_RECORDS_SLOT]
        try:
            item_records.validate_label_entry(list(entries) if isinstance(entries, (list, tuple)) else [], path=ITEM_RECORDS_SLOT)
        except UiDocError as exc:
            raise TaskManagerDeclError(f"{where}: {ITEM_RECORDS_SLOT} takes exactly one entry, {{label}} (the noun its records are)") from exc
    if GUIDE_SLOT not in contribute and COMMAND_ACTION_SLOT not in contribute and not provided and not records:
        return None
    if HOOKS_PERMISSION not in permissions:
        raise TaskManagerDeclError(f"{where}: a Task Manager slot or contract needs the {HOOKS_PERMISSION} permission in [permissions].app")
    guide = None
    if GUIDE_SLOT in contribute:
        entries = contribute[GUIDE_SLOT]
        if not isinstance(entries, (list, tuple)) or len(entries) != 1:
            raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} takes exactly one entry")
        guide = _guide(entries[0], where)
    actions = _actions(list(contribute[COMMAND_ACTION_SLOT]) if COMMAND_ACTION_SLOT in contribute else None, where)
    if actions and COMMAND_ACTION_SERVICE not in provided:
        raise TaskManagerDeclError(f"{where}: {COMMAND_ACTION_SLOT} buttons need [[services.provides]] {COMMAND_ACTION_SERVICE} to answer their clicks")
    if COMMAND_ACTION_SERVICE in provided and not actions:
        raise TaskManagerDeclError(f"{where}: {COMMAND_ACTION_SERVICE} is provided but {COMMAND_ACTION_SLOT} declares no button")
    return TaskManagerDecl(guide=guide, review_guard=REVIEW_GUARD_SERVICE in provided, command_actions=actions)


def with_guide_text(decl: Optional[TaskManagerDecl], code_root: Path, where: str) -> Optional[TaskManagerDecl]:
    if decl is None or decl.guide is None:
        return decl
    path = Path(code_root) / decl.guide.file
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > GUIDE_MAX_BYTES:
            raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} file must be a regular file of at most {GUIDE_MAX_BYTES} bytes")
        text = clean(path.read_text(encoding="utf-8"), GUIDE_MAX_BYTES, lines=True).strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} file cannot be read ({type(exc).__name__})") from exc
    if not text:
        raise TaskManagerDeclError(f"{where}: {GUIDE_SLOT} file is empty")
    guide = GuideDecl(**{**decl.guide.__dict__, "text": text})
    return TaskManagerDecl(guide=guide, review_guard=decl.review_guard, command_actions=decl.command_actions)


__all__ = ["COMMAND_ACTION_METHOD", "COMMAND_ACTION_SERVICE", "COMMAND_ACTION_SLOT", "CommandActionDecl", "GUIDE_SLOT", "GuideDecl", "HOOKS_PERMISSION",
           "HOST_CONTRACTS", "REVIEW_GUARD_METHOD", "REVIEW_GUARD_SERVICE", "TaskManagerDecl", "TaskManagerDeclError", "clean",
           "parse_task_manager", "with_guide_text"]
