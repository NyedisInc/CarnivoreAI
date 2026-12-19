
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

STEP_PREFLIGHT = "preflight"
STEP_HANDOFF = "handoff"
STEP_TURN_END = "turn_end"
STEP_RECORD = "record_conversation"
STEP_QUIET = "quiet_check"
STEP_CLEAR = "clear"
STEP_REBIND = "rebind"
STEP_POINTER = "pointer_prompt"
STEP_VERIFY = "verify"

JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_FAILED = "failed"

CODE_NOT_FOUND = "session_not_found"
CODE_REMOTE = "remote_host"
CODE_NOT_CLAUDE = "not_claude"
CODE_NOT_LIVE = "session_not_live"
CODE_BUSY = "session_busy"
CODE_NO_WORKDIR = "no_working_dir"
CODE_NO_CONVERSATION = "no_conversation"
CODE_HANDOFF_MISSING = "handoff_missing"
CODE_HANDOFF_EMPTY = "handoff_empty"
CODE_HANDOFF_STALE = "handoff_stale"
CODE_HANDOFF_OUTSIDE = "handoff_path_refused"
CODE_SELF_NEEDS_HANDOFF = "self_rotation_needs_handoff"
CODE_IN_PROGRESS = "rotate_in_progress"
CODE_TIMEOUT = "timeout"
CODE_SEND_REFUSED = "send_refused"
CODE_NOT_TAKEN = "prompt_not_taken"
CODE_IO = "io_error"
CODE_SHUTTING_DOWN = "server_shutting_down"

MODE_FAST = "fast"
MODE_FULL = "full"
ROTATE_MODES = (MODE_FAST, MODE_FULL)


@dataclass(frozen=True)
class RotateTimings:

    poll_s: float = 1.0
    fast_poll_s: float = 0.25
    settle_polls: int = 2
    handoff_wait_s: float = 600.0
    turn_end_wait_s: float = 900.0
    rebind_wait_s: float = 75.0
    pointer_retry_s: float = 45.0
    verify_wait_s: float = 60.0
    given_file_window_s: float = 900.0
    quiet_wait_s: float = 10.0
    clock_slack_s: float = 2.0


class RotateError(Exception):

    def __init__(self, step: str, code: str, message: str) -> None:
        super().__init__(f"{step}: {code}: {message}")
        self.step = step
        self.code = code
        self.message = message


@dataclass
class StepRecord:

    name: str
    ok: Optional[bool] = None
    detail: str = ""
    elapsed_s: float = 0.0


@dataclass
class RotateJob:

    job_id: str
    session_id: str
    started_at: float
    lock_key: str = ""
    status: str = JOB_RUNNING
    steps: List[StepRecord] = field(default_factory=list)
    old_conversation_id: Optional[str] = None
    new_conversation_id: Optional[str] = None
    handoff_path: Optional[str] = None
    failed_step: Optional[str] = None
    code: Optional[str] = None
    message: Optional[str] = None
    cleared: bool = False
    recovery: List[str] = field(default_factory=list)
