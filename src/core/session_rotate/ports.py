
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Protocol

SEND_HANDOFF_ASK = "handoff_ask"
SEND_CLEAR = "clear"
SEND_POINTER = "pointer"


@dataclass(frozen=True)
class SessionFacts:

    family: Optional[str]
    live: bool
    remote: bool
    tmux_name: Optional[str]
    working_dir: Optional[str]
    conversation_id: Optional[str]
    session_uuid: Optional[str] = None


class SendRefused(Exception):

    def __init__(self, code: str, message: str, nothing_landed: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.nothing_landed = nothing_landed


class RotatePorts(Protocol):

    async def facts(self) -> Optional[SessionFacts]:
        ...

    def bind_job(self, job_id: str) -> None:
        ...

    async def confirm_quiet_now(self) -> bool:
        ...

    async def notify_owner(self, text: str) -> bool:
        ...

    async def wake_held_deliveries(self) -> None:
        ...

    async def nothing_running(self) -> bool:
        ...

    async def is_resting(self) -> bool:
        ...

    async def send(self, text: str, *, mode: str = SEND_HANDOFF_ASK) -> None:
        ...

    def is_shutting_down(self) -> bool:
        ...

    def state_dir(self) -> Optional[Path]:
        ...

    async def poke_watcher(self) -> None:
        ...

    async def write_inflight(self, record: Any) -> None:
        ...

    async def delete_inflight(self, job_id: str) -> None:
        ...

    async def conversation_id(self) -> Optional[str]:
        ...

    async def transcript_path(self, conversation_id: str, working_dir: Optional[str]) -> Optional[Path]:
        ...

    async def prompt_took(self, conversation_id: str, marker: str, working_dir: Optional[str]) -> bool:
        ...
