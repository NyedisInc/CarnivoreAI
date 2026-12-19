
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, AbstractSet, Dict, List, Optional, Protocol, Sequence, Tuple

from src.core.session_delivery import port
from src.core.timeline.model import TimelineEvent

Row = Dict[str, Any]
ROW_FIELDS: Tuple[str, ...] = (
    "id", "seq", "session_uuid", "body", "state", "reason", "offer", "stop_kind", "conv", "after", "after_serial", "sent_at_pos",
    "post_mark", "attempts", "pasted_at", "ids", "queue_event", "bound_event", "bound_offset", "turn", "replaces", "created_at", "updated_at",
    "client_id")

ROW_LISTED, ROW_ARCHIVED, ROW_MISSING = "listed", "archived", "missing"
STOP_BEFORE_ENTER: str = "stopped_before_enter"
STOP_NOT_SUBMITTED: str = "not_submitted"
STOP_UNKNOWN: str = "unknown"
OFFER_SEND_IT: str = "send_it"
REASON_LEFT: str = "left_alone"


class ChatRefused(Exception):

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code, self.message = code, message or code


@dataclass(frozen=True)
class Subject:

    session_uuid: str
    family: str


@dataclass(frozen=True)
class Target:

    session_id: str
    asleep: bool
    dead: bool


@dataclass(frozen=True)
class Mark:

    conv: Optional[str]
    offset: int
    serial: Optional[str]


@dataclass(frozen=True)
class FeedPage:

    events: List[TimelineEvent]
    end: int
    serial: Optional[str]
    at_end: bool
    reset: Optional[str] = None


class WakeFailed(Exception):
    pass


class RowStore(Protocol):

    def insert(self, row: Row) -> Row:
        ...

    def insert_once(self, row: Row) -> Tuple[Row, bool]:
        ...

    def get(self, row_id: str) -> Optional[Row]:
        ...

    def update(self, row_id: str, **fields: Any) -> Optional[Row]:
        ...

    def for_session(self, session_uuid: str, states: Optional[AbstractSet[str]] = None) -> List[Row]:
        ...

    def recent(self, session_uuid: str, limit: int) -> List[Row]:
        ...

    def pending(self, session_uuid: str) -> List[Row]:
        ...

    def claimed_events(self, session_uuid: str) -> AbstractSet[str]:
        ...

    def set_status(self, row_ids: Sequence[str], status: str, *, reason: Optional[str] = None, batch_id: Optional[str] = None,
                   only_from: Sequence[str] = (), unless_reason: Sequence[str] = ()) -> List[str]:
        ...

    def supersede_and_insert(self, old_id: str, only_from: Sequence[str], reason: str, row: Row) -> Optional[Row]:
        ...

    def sessions_with(self, states: AbstractSet[str]) -> List[str]:
        ...

    def awaiting(self, reason: str) -> List[Row]:
        ...

    def queued(self, session_uuid: Optional[str] = None) -> List[Row]:
        ...


class EventFeed(Protocol):

    def mark(self, session_uuid: str) -> Mark:
        ...

    def read(self, session_uuid: str, conv: str, after: int, serial: Optional[str]) -> FeedPage:
        ...

    def text_of(self, session_uuid: str, event: TimelineEvent) -> Optional[str]:
        ...

    def current_conv(self, session_uuid: str) -> Optional[str]:
        ...


class Host(Protocol):

    adapter: port.DeliveryAdapter

    async def resolve(self, key: str) -> Subject:
        ...

    async def target(self, session_uuid: str) -> Optional[Target]:
        ...

    def forget_listing(self) -> None:
        ...

    async def row_state(self, session_uuid: str) -> Optional[str]:
        ...

    async def wake(self, session_uuid: str) -> None:
        ...

    async def label(self, session_uuid: str) -> Optional[str]:
        ...

    async def submit_box(self, session_id: str, body: str) -> None:
        ...

    async def box_holds_body(self, session_id: str, body: str) -> Optional[bool]:
        ...

    async def press_key(self, key: str, name: str) -> Dict[str, Any]:
        ...


async def row_blocks_messages(host: "Host", session_uuid: str, state: Optional[str], *, just_ended: bool = False) -> bool:
    if state == ROW_ARCHIVED:
        if just_ended:
            return True
        target = await host.target(session_uuid)
        return target is None or target.asleep or target.dead
    return state == ROW_MISSING
