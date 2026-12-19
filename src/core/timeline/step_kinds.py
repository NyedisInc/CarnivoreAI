
from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, Mapping, Optional
from urllib.parse import urlsplit

import structlog

log = structlog.get_logger(__name__)

KIND_READ, KIND_EDIT, KIND_WRITE, KIND_COMMAND, KIND_SEARCH, KIND_WEB = "read", "edit", "write", "command", "search", "web"
KIND_AGENT, KIND_TASK, KIND_MESSAGE, KIND_QUESTION, KIND_SKILL, KIND_OTHER = "agent", "task", "message", "question", "skill", "other"
KIND_BROWSER = "browser"
MAX_TARGET_CHARS: int = 160
TOOL_KINDS: Mapping[str, str] = {
    "Read": KIND_READ, "NotebookRead": KIND_READ, "Edit": KIND_EDIT, "MultiEdit": KIND_EDIT, "NotebookEdit": KIND_EDIT, "Write": KIND_WRITE,
    "Bash": KIND_COMMAND, "BashOutput": KIND_COMMAND, "KillShell": KIND_COMMAND, "Monitor": KIND_COMMAND, "TaskOutput": KIND_COMMAND,
    "TaskStop": KIND_COMMAND, "Grep": KIND_SEARCH, "Glob": KIND_SEARCH, "ToolSearch": KIND_SEARCH, "WebFetch": KIND_WEB, "WebSearch": KIND_WEB,
    "Agent": KIND_AGENT, "Task": KIND_AGENT, "TodoWrite": KIND_TASK, "TaskCreate": KIND_TASK, "TaskUpdate": KIND_TASK, "TaskList": KIND_TASK,
    "TaskGet": KIND_TASK, "SendMessage": KIND_MESSAGE, "AskUserQuestion": KIND_QUESTION, "Skill": KIND_SKILL,
}
MCP_PREFIX_KINDS: Mapping[str, str] = {
    "task_manager_": KIND_TASK, "crosstalk_": KIND_MESSAGE, "session_send_message": KIND_MESSAGE, "session_send_and_wait": KIND_MESSAGE,
    "messaging_send": KIND_MESSAGE, "review_send": KIND_MESSAGE, "notify": KIND_MESSAGE,
}
BROWSER_SERVERS = frozenset({"claude-in-chrome", "claude-browser", "chrome-devtools", "browsermcp", "browser-use", "browserbase", "stagehand"})
_BROWSER_WORDS = frozenset({"chrome", "chromium", "firefox", "playwright", "puppeteer", "selenium", "webdriver"})
_WORD_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_MCP_RE = re.compile(r"\Amcp__([^_].*?)__(.+)\Z")
_PATH_KEYS = ("file_path", "notebook_path", "path")
_PEER_KEYS = ("to", "recipient", "target")
PEER_OBJECT_KEYS = ("name", "id", "to", "target")
TARGET_TEXT_KEYS = (*_PATH_KEYS, "command", "description", "bash_id", "shell_id", "task_id", "taskId", "pattern", "query", "url", "subagent_type",
                    "title", "subject", "item", "id", "skill", "to", "recipient", "target")
_PEERS_SHOWN = 3
_PEER_NAME_CHARS = 60


def _names_browser(name: str) -> bool:
    lowered = name.lower()
    words = [w for w in _WORD_SPLIT_RE.split(lowered) if w]
    return (lowered.replace("_", "-") in BROWSER_SERVERS or any(w in _BROWSER_WORDS for w in words)
            or bool(words) and words[-1] == "browser")


def _drives_browser(server: str, tail: str) -> bool:
    return _names_browser(server) or _names_browser(tail.split("__", 1)[0] if "__" in tail else "")


def kind_of(name: str) -> str:
    if name in TOOL_KINDS:
        return TOOL_KINDS[name]
    found = _MCP_RE.match(name)
    if found:
        tail = found.group(2)
        named = next((kind for prefix, kind in MCP_PREFIX_KINDS.items() if tail.startswith(prefix)), None)
        return named or (KIND_BROWSER if _drives_browser(found.group(1), tail) else KIND_OTHER)
    return KIND_OTHER


def mcp_words(name: str) -> str:
    found = _MCP_RE.match(name)
    return f"{found.group(1)}: {found.group(2).replace('_', ' ')}" if found else name


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    return value if isinstance(value, str) else ""


def _first(tool_input: Mapping[str, Any], keys: Any) -> str:
    return next((t for t in (_text(tool_input.get(k)) for k in keys) if t.strip()), "")


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def _file_target(tool_input: Mapping[str, Any], working_dir: Any, relative: bool) -> str:
    path = next((v for v in (tool_input.get(k) for k in _PATH_KEYS) if isinstance(v, str) and v.strip()), "")
    if not path:
        return ""
    if relative and isinstance(working_dir, str) and working_dir:
        base = working_dir.rstrip("/") + "/"
        return path[len(base):] if path.startswith(base) else path
    return os.path.basename(path.rstrip("/")) or path


def _web_target(tool_input: Mapping[str, Any]) -> str:
    url = _text(tool_input.get("url"))
    if url:
        try:
            parts = urlsplit(url)
        except ValueError as exc:
            log.debug("step_target_url_unparsed", error=type(exc).__name__)
            return re.split(r"[?#]", url, maxsplit=1)[0]
        return (parts.hostname or "") + parts.path.rstrip("/") if parts.hostname else re.split(r"[?#]", url, maxsplit=1)[0]
    return _first(tool_input, ("query",))


def _task_target(name: str, tool_input: Mapping[str, Any]) -> str:
    title = _first(tool_input, ("title", "subject"))
    if title:
        return title
    item = _first(tool_input, ("item", "task_id", "taskId", "id"))
    if item:
        return f"item {item}"
    todos = tool_input.get("todos")
    return f"{len(todos)} todos" if isinstance(todos, list) else ""


def _peer_name(peer: Any) -> str:
    return _first(peer, PEER_OBJECT_KEYS) if isinstance(peer, dict) else _text(peer)


def _message_target(tool_input: Mapping[str, Any]) -> str:
    peers = tool_input.get("to")
    if isinstance(peers, list):
        names = [n[:_PEER_NAME_CHARS] for n in (_peer_name(p) for p in peers[:_PEERS_SHOWN]) if n]
        rest = len(peers) - len(names)
        if names:
            return ", ".join(names) + (f" +{rest} more" if rest > 0 else "")
        return _first(tool_input, _PEER_KEYS[1:])
    return _first(tool_input, _PEER_KEYS)


def _question_target(tool_input: Mapping[str, Any]) -> str:
    questions = tool_input.get("questions")
    first = questions[0] if isinstance(questions, list) and questions else None
    return _text(first.get("question")) if isinstance(first, dict) else ""


def _command_target(tool_input: Mapping[str, Any]) -> str:
    line = _first_line(_text(tool_input.get("command")))
    return line or _first_line(_text(tool_input.get("description"))) or _first(tool_input, ("bash_id", "shell_id", "task_id", "taskId"))


_BY_KIND: Dict[str, Callable[[str, Mapping[str, Any]], str]] = {
    KIND_COMMAND: lambda _n, i: _command_target(i),
    KIND_SEARCH: lambda _n, i: _first_line(_first(i, ("pattern", "query"))),
    KIND_WEB: lambda _n, i: _web_target(i),
    KIND_AGENT: lambda _n, i: _first_line(_first(i, ("description", "subagent_type"))),
    KIND_TASK: lambda n, i: _task_target(n, i),
    KIND_MESSAGE: lambda _n, i: _message_target(i),
    KIND_QUESTION: lambda _n, i: _first_line(_question_target(i)),
    KIND_SKILL: lambda _n, i: _first(i, ("skill",)),
}


def _cut(text: str) -> str:
    one = " ".join(text.split())
    return one if len(one) <= MAX_TARGET_CHARS else one[:MAX_TARGET_CHARS - 1] + "…"


def target_of(name: str, tool_input: Any, working_dir: Any, relative: bool = False, finish: Callable[[str], str] = _cut,
              shown_name: Optional[str] = None) -> str:
    words = shown_name if shown_name is not None else name
    if not isinstance(tool_input, dict):
        return ""
    kind = kind_of(name)
    if kind in (KIND_READ, KIND_EDIT, KIND_WRITE):
        text = _file_target(tool_input, working_dir, relative)
    else:
        text = _BY_KIND.get(kind, lambda _n, _i: "")(name, tool_input)
    if not text and name.startswith("mcp__"):
        text = mcp_words(words)
    return finish(text) if text else (finish(mcp_words(words)) if kind == KIND_OTHER else "")
