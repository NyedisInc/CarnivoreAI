
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from src.core.mcp.caller import AgentCaller, TOKEN_ID_PREFIX
from src.core.timers.redact import redact

EVENT_AGENT_MESSAGE = "agent.message"
EVENT_AGENT_FINISHED = "agent.finished"
EVENT_APPROVAL_REQUIRED = "approval.required"

APPROVAL_KINDS = ("agent_action", "permission", "question", "plan_approval", "folder_trust")
MAX_FILTER_LEN = 128
MAX_SUMMARY_CHARS = 512


class FilterValidationError(ValueError):
    pass


class FilterAuthorizationError(PermissionError):
    pass


@dataclass(frozen=True)
class EventSpec:

    name: str
    description: str
    input_schema: dict[str, Any]
    payload_schema: dict[str, Any]
    allowed_filters: frozenset[str]

    def to_rpc(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "delivery": ["webhook"],
            "inputSchema": self.input_schema,
            "payloadSchema": self.payload_schema,
        }


SPECS: dict[str, EventSpec] = {
    EVENT_AGENT_MESSAGE: EventSpec(
        name=EVENT_AGENT_MESSAGE,
        description=(
            "A direct agent message addressed to this client (crosstalk reply) "
            "or a scoped Carnivore agent notification."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "thread_id": {
                    "type": "string",
                    "description": "Optional crosstalk thread ID to monitor.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional source session ID filter.",
                },
                "project": {
                    "type": "string",
                    "description": "Optional project name filter.",
                },
            },
            "additionalProperties": False,
        },
        payload_schema={
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
                "source": {"type": "string", "enum": ["crosstalk", "notify", "approval"]},
                "thread_id": {"type": ["string", "null"]},
                "in_reply_to": {"type": ["string", "null"]},
                "sender_id": {"type": "string"},
                "sender_name": {"type": "string"},
                "session_id": {"type": ["string", "null"]},
                "project": {"type": ["string", "null"]},
                "summary": {"type": "string"},
                "text": {"type": "string", "description": "Plain-text version of an approval request, readable aloud."},
                "approval": {"type": "object", "description": "source=approval: an owner request with a one-time link; only the owner's signed-in click on the link decides it."},
            },
            "required": ["message_id", "source", "sender_id", "sender_name", "summary"],
            "additionalProperties": False,
        },
        allowed_filters=frozenset({"thread_id", "session_id", "project"}),
    ),
    EVENT_AGENT_FINISHED: EventSpec(
        name=EVENT_AGENT_FINISHED,
        description="A monitored local Carnivore agent session finished its current turn.",
        input_schema={
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Optional session ID filter.",
                },
                "project": {
                    "type": "string",
                    "description": "Optional project name filter.",
                },
            },
            "additionalProperties": False,
        },
        payload_schema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "session_name": {"type": "string"},
                "project": {"type": ["string", "null"]},
                "status": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": ["session_id", "session_name", "status", "summary"],
            "additionalProperties": False,
        },
        allowed_filters=frozenset({"session_id", "project"}),
    ),
    EVENT_APPROVAL_REQUIRED: EventSpec(
        name=EVENT_APPROVAL_REQUIRED,
        description=(
            "An owner approval or interactive prompt is waiting in Carnivore. "
            "Read-only alert; owner approval remains required in Carnivore."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Optional session ID filter.",
                },
                "project": {
                    "type": "string",
                    "description": "Optional project name filter.",
                },
                "approval_kind": {
                    "type": "string",
                    "enum": list(APPROVAL_KINDS),
                    "description": "Optional approval kind filter.",
                },
            },
            "additionalProperties": False,
        },
        payload_schema={
            "type": "object",
            "properties": {
                "approval_id": {"type": "string"},
                "approval_kind": {"type": "string", "enum": list(APPROVAL_KINDS)},
                "session_id": {"type": ["string", "null"]},
                "session_name": {"type": ["string", "null"]},
                "project": {"type": ["string", "null"]},
                "action": {"type": ["string", "null"]},
                "summary": {"type": "string"},
                "owner_approval_required": {"type": "boolean"},
            },
            "required": ["approval_id", "approval_kind", "summary", "owner_approval_required"],
            "additionalProperties": False,
        },
        allowed_filters=frozenset({"session_id", "project", "approval_kind"}),
    ),
}


def list_events_for_caller(caller: AgentCaller) -> list[dict[str, Any]]:
    if not caller.current_session_id:
        return []
    principal = principal_id_for(caller)
    out = []
    for spec in SPECS.values():
        wire = spec.to_rpc()
        if is_bridge_event(spec.name, principal):
            wire["description"] = (
                spec.description + " One bridge per account: subscribe once with no arguments and "
                "correlate each reply by its thread_id and session_id."
            )
            wire["inputSchema"] = {"type": "object", "properties": {}, "additionalProperties": False}
        out.append(wire)
    return out


def canonical_arguments(arguments: Mapping[str, Any]) -> str:
    return json.dumps(dict(arguments), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def is_bridge_event(event_name: str, principal_id: str) -> bool:
    return event_name == EVENT_AGENT_MESSAGE and principal_id.startswith(TOKEN_ID_PREFIX)


def _clean_filter_string(key: str, value: Any) -> str:
    if not isinstance(value, str):
        raise FilterValidationError(f"filter {key!r} must be a string")
    text = value.strip()
    if not text or len(text) > MAX_FILTER_LEN:
        raise FilterValidationError(f"filter {key!r} must be 1 to {MAX_FILTER_LEN} characters")
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in text):
        raise FilterValidationError(f"filter {key!r} contains disallowed control characters")
    return text


def validate_and_authorize_filters(
    caller: AgentCaller,
    event_name: Any,
    arguments: Any,
    *,
    thread_participant_check: Optional[Any] = None,
) -> dict[str, str]:
    if not isinstance(event_name, str) or event_name not in SPECS:
        raise FilterValidationError(f"unknown event: {event_name!r}")
    spec = SPECS[event_name]
    if arguments is None:
        raw_args: dict[str, Any] = {}
    elif isinstance(arguments, dict):
        raw_args = arguments
    else:
        raise FilterValidationError("arguments must be a JSON object")

    unknown = sorted(set(raw_args) - spec.allowed_filters)
    if unknown:
        raise FilterValidationError(f"unsupported filter keys for {event_name}: {', '.join(unknown)}")

    cleaned: dict[str, str] = {}
    for key, val in raw_args.items():
        if val is None:
            continue
        cleaned_val = _clean_filter_string(key, val)
        if key == "approval_kind" and cleaned_val not in APPROVAL_KINDS:
            raise FilterValidationError(
                f"approval_kind must be one of: {', '.join(APPROVAL_KINDS)}"
            )
        if key == "session_id" and cleaned_val.startswith("remote:"):
            raise FilterAuthorizationError("remote peer sessions cannot be subscribed to here")
        cleaned[key] = cleaned_val

    if event_name == EVENT_AGENT_MESSAGE and "thread_id" in cleaned:
        principal_key = principal_id_for(caller)
        if thread_participant_check is not None:
            allowed = thread_participant_check(cleaned["thread_id"], principal_key)
            if allowed is False:
                raise FilterAuthorizationError(
                    "caller is not a participant in the requested crosstalk thread"
                )
    return cleaned


def principal_id_for(caller: AgentCaller) -> str:
    if caller.from_token:
        return caller.current_session_id
    return f"pane:{caller.tmux_name}"


def scrub_summary(text: Any, max_chars: int = MAX_SUMMARY_CHARS) -> str:
    raw = str(text or "")
    cleaned = "".join(
        " " if ch in "\n\r\t" else ch
        for ch in raw
        if ch in "\n\r\t" or unicodedata.category(ch) != "Cc"
    ).strip()
    if not cleaned:
        return ""
    scrubbed = redact(cleaned)
    if len(scrubbed) > max_chars:
        return scrubbed[: max_chars - 3].rstrip() + "..."
    return scrubbed


def matches_subscription(
    *,
    event_name: str,
    data: Mapping[str, Any],
    target_principal: Optional[str],
    sub_principal: str,
    sub_event_name: str,
    sub_filters: Mapping[str, Any],
) -> bool:
    if event_name != sub_event_name:
        return False
    if target_principal is not None:
        if target_principal != sub_principal:
            return False
    elif event_name == EVENT_AGENT_MESSAGE and sub_principal.startswith(TOKEN_ID_PREFIX):
        if not any(bool(sub_filters.get(k)) for k in ("session_id", "project")):
            return False
    for key, expected in sub_filters.items():
        if not expected:
            continue
        actual = data.get(key)
        if actual != expected:
            return False
    return True


def build_crosstalk_message_payload(message: Mapping[str, Any]) -> dict[str, Any]:
    sender_id = str(message.get("sender_id") or message.get("sender_key") or "unknown")
    sender_name = scrub_summary(message.get("sender_name") or sender_id, max_chars=80) or "agent"
    summary = scrub_summary(message.get("text") or "", max_chars=MAX_SUMMARY_CHARS)
    if not summary:
        summary = "new agent message"
    return {
        "message_id": str(message.get("id") or ""),
        "source": "crosstalk",
        "thread_id": str(message["thread"]) if message.get("thread") else None,
        "in_reply_to": str(message["in_reply_to"]) if message.get("in_reply_to") else None,
        "sender_id": sender_id,
        "sender_name": sender_name,
        "session_id": sender_id if not sender_id.startswith("mcp-token:") else None,
        "project": None,
        "summary": summary,
    }


def build_notify_event(event: Any) -> Optional[tuple[str, dict[str, Any], Optional[str]]]:
    origin = getattr(event, "origin", "local")
    session_id = getattr(event, "session_id", None)
    if origin != "local" or (isinstance(session_id, str) and session_id.startswith("remote:")):
        return None

    type_id = str(getattr(event, "type_id", "") or "")
    session_name = scrub_summary(getattr(event, "session_ref", "") or session_id or "session", max_chars=80)
    project = scrub_summary(getattr(event, "project", ""), max_chars=80) or None
    title = scrub_summary(getattr(event, "title", ""), max_chars=160)
    details = scrub_summary(getattr(event, "details", ""), max_chars=MAX_SUMMARY_CHARS)
    summary = details or title or type_id

    if type_id == "session.finished":
        if not session_id:
            return None
        return (
            EVENT_AGENT_FINISHED,
            {
                "session_id": str(session_id),
                "session_name": session_name or str(session_id),
                "project": project,
                "status": "finished",
                "summary": summary or "turn finished",
            },
            None,
        )

    if type_id == "agent.message":
        msg_id = str(getattr(event, "instance_key", "") or getattr(event, "toast_id", "") or "notify")
        return (
            EVENT_AGENT_MESSAGE,
            {
                "message_id": msg_id,
                "source": "notify",
                "thread_id": None,
                "in_reply_to": None,
                "sender_id": str(session_id or "carnivore"),
                "sender_name": session_name or "agent",
                "session_id": str(session_id) if session_id else None,
                "project": project,
                "summary": summary or "agent notification",
            },
            None,
        )

    approval_map = {
        "approval.agent_action": "agent_action",
        "approval.folder_trust": "folder_trust",
        "session.permission": "permission",
        "session.question": "question",
        "session.plan_approval": "plan_approval",
    }
    approval_kind = approval_map.get(type_id)
    if approval_kind is not None:
        approval_id = str(getattr(event, "instance_key", "") or getattr(event, "toast_id", "") or "approval")
        action = str(getattr(event, "kind", "") or "") or None
        return (
            EVENT_APPROVAL_REQUIRED,
            {
                "approval_id": approval_id,
                "approval_kind": approval_kind,
                "session_id": str(session_id) if session_id else None,
                "session_name": session_name or None,
                "project": project,
                "action": action,
                "summary": title or summary or "owner approval required",
                "owner_approval_required": True,
            },
            None,
        )
    return None
