
from __future__ import annotations

import asyncio
import shlex
import sys
import uuid
from pathlib import Path
from typing import Optional

import pytest

from src.core.session_rotate import handoff as handoff_mod
from src.core.session_rotate.jobs import JobStore
from src.core.session_rotate.machine import Clock, RotateRequest, preflight, run_rotation
from src.core.session_rotate.model import JOB_SUCCEEDED, RotateTimings
from src.core.session_rotate.ports import SessionFacts
from src.core.tmux_backend import TmuxBackend
from tests.socket_guard import TEST_SOCKET_NAME

AGENT = Path(__file__).with_name("fake_agent.py")
TIMINGS = RotateTimings(poll_s=0.2, settle_polls=2, handoff_wait_s=15, turn_end_wait_s=15, rebind_wait_s=10, pointer_retry_s=5,
                        verify_wait_s=10, quiet_wait_s=3)


class PaneIdentity:

    def __init__(self, backend: TmuxBackend, state: Path, work: Path) -> None:
        self.backend, self.state, self.work = backend, state, work

    async def facts(self) -> Optional[SessionFacts]:
        return SessionFacts("claude", True, False, "fake", str(self.work), await self.conversation_id())

    def bind_job(self, job_id: str) -> None:
        pass

    async def confirm_quiet_now(self) -> bool:
        return not (self.state / "busy").exists()

    async def wake_held_deliveries(self) -> None:
        pass

    async def notify_owner(self, text: str) -> bool:
        return True

    async def nothing_running(self) -> bool:
        return not (self.state / "busy").exists()

    async def is_resting(self) -> bool:
        return not (self.state / "busy").exists()

    async def send(self, text: str) -> None:
        await self.backend.paste_and_submit(text)

    async def conversation_id(self) -> Optional[str]:
        path = self.state / "conversation"
        return path.read_text() if path.exists() else None

    async def transcript_path(self, conversation_id: str, working_dir: Optional[str]) -> Optional[Path]:
        path = self.state / f"transcript-{conversation_id}.log"
        return path if path.exists() else None

    async def prompt_took(self, conversation_id: str, marker: str, working_dir: Optional[str]) -> bool:
        path = self.state / f"transcript-{conversation_id}.log"
        return path.exists() and marker in path.read_text()


async def _wait_for(path: Path, seconds: float = 8.0) -> None:
    for _ in range(int(seconds / 0.1)):
        if path.exists():
            return
        await asyncio.sleep(0.1)
    raise AssertionError(f"{path} never appeared; the fake agent did not start")


@pytest.mark.real_tmux
def test_a_full_rotation_on_a_real_pane_moves_the_conversation_and_lands_the_pointer(tmp_path):
    work, state = tmp_path / "work", tmp_path / "state"
    work.mkdir()
    state.mkdir()
    backend = TmuxBackend(session_id="rot", working_dir=work, on_output=None, socket_name=TEST_SOCKET_NAME,
                          session_name=f"rot_{uuid.uuid4().hex[:6]}")

    async def go():
        await backend.start(command=shlex.join([sys.executable, str(AGENT), str(state)]))
        try:
            await _wait_for(state / "conversation")
            await asyncio.sleep(0.5)
            ports = PaneIdentity(backend, state, work)
            first = await ports.conversation_id()
            plan = await preflight(ports, RotateRequest(mode="full"), TIMINGS)
            job = JobStore().open_job("ses_real", "fake", "ok", plan.started_at)
            return first, await run_rotation(ports, job, plan, TIMINGS, Clock()), ports
        finally:
            await backend.stop()

    first, job, ports = asyncio.run(go())
    assert job.status == JOB_SUCCEEDED, (job.failed_step, job.code, job.message, [(s.name, s.ok, s.detail) for s in job.steps])
    assert job.old_conversation_id == first and job.new_conversation_id not in (None, first)
    handoff = Path(job.handoff_path)
    assert handoff.parent == work / handoff_mod.HANDOFF_DIR and "Previous conversation id: " + first in handoff.read_text()
    new_log = (state / f"transcript-{job.new_conversation_id}.log").read_text()
    assert str(handoff) in new_log and first in new_log
    assert "/clear" in (state / f"transcript-{first}.log").read_text()
