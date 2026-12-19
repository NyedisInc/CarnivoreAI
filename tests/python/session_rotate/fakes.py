
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from src.core.session_rotate.machine import Clock
from src.core.session_rotate.model import RotateTimings
from src.core.session_rotate.ports import SEND_HANDOFF_ASK, SendRefused, SessionFacts

FAST = RotateTimings(poll_s=1.0, fast_poll_s=0.25, settle_polls=2, handoff_wait_s=20, turn_end_wait_s=20, rebind_wait_s=10,
                     pointer_retry_s=10, verify_wait_s=10, given_file_window_s=900, quiet_wait_s=5)
VALID_HANDOFF_TEXT = (
    "# Handoff\n\n"
    "## Goal\nFinish the rotation test cleanly with enough detail so the next conversation can resume without guessing.\n\n"
    "## Current State\nAll prerequisite checks passed and the workspace is ready for continuation.\n\n"
    "## Next Steps\nContinue verifying the remaining checklist items.\n"
)


class FakeClock:

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.t = start
        self.hooks: list = []

    async def sleep(self, seconds: float) -> None:
        self.t += seconds
        for hook in self.hooks:
            hook()

    def clock(self) -> Clock:
        return Clock(now=lambda: self.t, monotonic=lambda: self.t, sleep=self.sleep)


@dataclass
class FakeSession:

    working_dir: Path
    clock: FakeClock
    family: Optional[str] = "claude"
    live: bool = True
    remote: bool = False
    busy: bool = False
    fresh_busy: bool = False
    resting: bool = True
    conversation: str = "old-conv-0000"
    handoff_after: Optional[float] = 3.0
    clear_moves_id: bool = True
    clear_delay: float = 2.0
    pointer_visible: bool = True
    refuse_pointer_times: int = 0
    shutting_down: bool = False
    sent: List[str] = field(default_factory=list)
    send_modes: List[tuple] = field(default_factory=list)
    notices: List[str] = field(default_factory=list)
    wakes: int = 0
    watcher_pokes: int = 0
    inflight_written: List[object] = field(default_factory=list)
    inflight_deleted: List[str] = field(default_factory=list)
    job_id: Optional[str] = None
    _handoff_due: Optional[float] = None
    _clear_due: Optional[float] = None
    _marker: Optional[str] = None
    _handoff_path: Optional[Path] = None

    def __post_init__(self) -> None:
        self.clock.hooks.append(self._tick)

    def _tick(self) -> None:
        now = self.clock.t
        if self._handoff_due is not None and now >= self._handoff_due and self._handoff_path is not None:
            self._handoff_path.parent.mkdir(parents=True, exist_ok=True)
            self._handoff_path.write_text(VALID_HANDOFF_TEXT)
            os.utime(self._handoff_path, (now, now))
            self._handoff_due = None
        if self._clear_due is not None and now >= self._clear_due:
            self.conversation = "new-conv-1111"
            self._clear_due = None

    async def facts(self) -> Optional[SessionFacts]:
        return SessionFacts(self.family, self.live, self.remote, "carnivore_fake", str(self.working_dir), self.conversation,
                            session_uuid="sess-uuid-fake")

    def bind_job(self, job_id: str) -> None:
        self.job_id = job_id

    def is_shutting_down(self) -> bool:
        return self.shutting_down

    def state_dir(self) -> Optional[Path]:
        return None

    async def poke_watcher(self) -> None:
        self.watcher_pokes += 1

    async def write_inflight(self, record: object) -> None:
        self.inflight_written.append(record)

    async def delete_inflight(self, job_id: str) -> None:
        self.inflight_deleted.append(job_id)

    async def confirm_quiet_now(self) -> bool:
        return not (self.busy or self.fresh_busy)

    async def wake_held_deliveries(self) -> None:
        self.wakes += 1

    async def notify_owner(self, text: str) -> bool:
        self.notices.append(text)
        return True

    async def nothing_running(self) -> bool:
        return not self.busy

    async def is_resting(self) -> bool:
        return self.resting

    async def send(self, text: str, *, mode: str = SEND_HANDOFF_ASK) -> None:
        self.send_modes.append((mode, text))
        if text.startswith("Write a handoff file at "):
            self._handoff_path = Path(text.split("Write a handoff file at ", 1)[1].split(" so ", 1)[0])
            if self.handoff_after is not None:
                self._handoff_due = self.clock.t + self.handoff_after
        elif text == "/clear":
            if self.clear_moves_id:
                self._clear_due = self.clock.t + self.clear_delay
        elif text.startswith("["):
            if self.refuse_pointer_times > 0:
                self.refuse_pointer_times -= 1
                raise SendRefused("pane_not_ready", "not at a ready prompt yet", True)
            self._marker = text[1:text.index("]")]
        self.sent.append(text)

    async def conversation_id(self) -> Optional[str]:
        return self.conversation

    async def transcript_path(self, conversation_id: str, working_dir: Optional[str]) -> Optional[Path]:
        return Path("/transcripts") / f"{conversation_id}.jsonl"

    async def prompt_took(self, conversation_id: str, marker: str, working_dir: Optional[str]) -> bool:
        return self.pointer_visible and self._marker == marker and conversation_id == self.conversation
