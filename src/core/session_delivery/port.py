
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, FrozenSet, Mapping, Optional, Protocol, Tuple, Union

import structlog

log = structlog.get_logger(__name__)

HTTP_REFUSED: int = 409
UNMAPPED: str = "unmapped"
INPUT_KIND_UNSUPPORTED: str = "input_kind_unsupported"
BODY_MESSAGE: str = "message"
BODY_DETAIL: str = "detail"
BODY_API_ERROR: str = "api_error"
DISPOSITION_HELD: str = "held"
DISPOSITION_UNCERTAIN: str = "uncertain"
DISPOSITION_FAILED: str = "failed"
STATE_RETURNED_TO_BOX: str = "returned_to_box"
VIA_PASTE: str = "paste"
VIA_CHANNEL: str = "channel"


@dataclass(frozen=True)
class TextInput:

    text: str
    meta: Mapping[str, str] = field(default_factory=dict)
    last_check: Optional[Callable[[], Awaitable[None]]] = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class CommandInput:

    command: str


@dataclass(frozen=True)
class AnswerInput:

    answer: str


@dataclass(frozen=True)
class AttachmentInput:

    path: str


SessionInput = Union[TextInput, CommandInput, AnswerInput, AttachmentInput]
BUILT_INPUT_KINDS: Tuple[type, ...] = (TextInput,)


@dataclass(frozen=True)
class PositionalReceipt:

    adapter: str
    sent_at_pos: Optional[int]
    body_norm: str
    delivered_via: str = VIA_PASTE


@dataclass(frozen=True)
class RecordReceipt:

    adapter: str
    uuid: str


Receipt = Union[PositionalReceipt, RecordReceipt]


@dataclass(frozen=True)
class RefusalRule:

    status: int
    body: str = BODY_MESSAGE
    disposition: str = DISPOSITION_FAILED


NEUTRAL_RULES: Mapping[str, RefusalRule] = {INPUT_KIND_UNSUPPORTED: RefusalRule(HTTP_REFUSED)}

REFUSAL_RULES: Dict[Tuple[str, str], RefusalRule] = {}


def register_rules(adapter: str, rules: Mapping[str, RefusalRule]) -> None:
    for code, rule in rules.items():
        REFUSAL_RULES[(adapter, code)] = rule


def _rule_for(adapter: str, code: str) -> Optional[RefusalRule]:
    return REFUSAL_RULES.get((adapter, code)) or NEUTRAL_RULES.get(code)


class DeliveryRefused(Exception):

    def __init__(self, adapter: str, code: str, message: str = "", session_id: str = "") -> None:
        super().__init__(message or code)
        self.adapter = adapter
        self.code = code
        self.message = message or code
        self.session_id = session_id
        self.mapped = _rule_for(adapter, code) is not None

    @property
    def qualified_code(self) -> str:
        return f"{self.adapter}.{self.code if self.mapped else UNMAPPED}"


class DeliveryAdapter(Protocol):

    name: str
    outbound_states: FrozenSet[str]

    async def deliver(self, session_id: str, item: SessionInput) -> Receipt:
        ...


def rule_for(refusal: DeliveryRefused) -> RefusalRule:
    rule = _rule_for(refusal.adapter, refusal.code)
    if rule is None:
        log.warning("delivery_refusal_unmapped", adapter=refusal.adapter, code=refusal.code, session_id=refusal.session_id)
        return RefusalRule(HTTP_REFUSED)
    return rule


def disposition(refusal: DeliveryRefused) -> str:
    return rule_for(refusal).disposition


def http_status(refusal: DeliveryRefused) -> int:
    return rule_for(refusal).status


def normalize_body(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).rstrip("\n")


async def deliver(adapter: DeliveryAdapter, session_id: str, item: SessionInput) -> Receipt:
    if not isinstance(item, BUILT_INPUT_KINDS):
        raise DeliveryRefused(adapter.name, INPUT_KIND_UNSUPPORTED, f"{type(item).__name__} is not built yet; use the terminal", session_id)
    return await adapter.deliver(session_id, item)
