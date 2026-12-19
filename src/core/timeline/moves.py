
from __future__ import annotations

from typing import Any, Dict, Optional

from src.core.timeline import prompts

_LOCAL_COMMAND_PREFIXES = ("<command-name>", "<command-message>", "<command-args>", "<local-command-")
_INJECTED_PREFIXES = (*_LOCAL_COMMAND_PREFIXES, *prompts.NOTIFICATION_PREFIXES, "<bash-input>", "<bash-stdout>", "<bash-stderr>", "<system-reminder>")


def _leading_text(record: Dict[str, Any]) -> str:
    content = (record.get("message") or {}).get("content") if isinstance(record.get("message"), dict) else None
    if isinstance(content, str):
        return content
    first = next((b.get("text") for b in content if isinstance(b, dict) and isinstance(b.get("text"), str)), "") if isinstance(content, list) else ""
    return first


def is_not_a_prompt(record: Dict[str, Any]) -> bool:
    plain = {**record, "isSidechain": False}
    if prompts.is_interrupt(plain) or (prompts.is_delivered(record) and not prompts.is_task_notification(record)):
        return False
    if prompts.origin_kind(record) == prompts.ORIGIN_KIND_HUMAN and prompts.is_typed(plain) and not prompts.is_task_notification(record):
        return False
    return not prompts.is_typed(plain) or _leading_text(record).lstrip().startswith(_INJECTED_PREFIXES)


MOVES_ALL, MOVES_OTHERS = "all", "others"


def record_move_kind(record: Any, check_assistant: bool = True) -> Optional[str]:
    if not isinstance(record, dict):
        return None
    kind = record.get("type")
    if kind == "user":
        return None if is_not_a_prompt(record) else MOVES_ALL
    if kind == "system" and record.get("subtype") == "turn_duration":
        return MOVES_ALL
    return MOVES_OTHERS if kind == "assistant" and check_assistant else None
