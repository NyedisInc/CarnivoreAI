
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

import structlog

from src.api.remote_route_guard import remote_target
from src.config import settings
from src.core.account_switch.continue_ready import settled_at_empty_prompt
from src.core.notifications import agent_message
from src.core.restart_live_gate import nothing_running
from src.core.session_rotate import journal as rotate_journal
from src.core.session_rotate.ports import (
    SEND_CLEAR,
    SEND_HANDOFF_ASK,
    SEND_POINTER,
    SendRefused,
    SessionFacts,
)
from src.core.sessions import guarded_paste
from src.core.sessions.guarded_paste import GateOptions, PasteRefused
from src.models.activity_status import RESTING

logger = structlog.get_logger()

MAX_TAIL_BYTES = 4 * 1024 * 1024
STATUS_DEAD = "dead"
ROTATION_SETTLE_S: float = 0.5


class LivePorts:

    def __init__(self, app_state: Any, session_id: str, *, state_dir: Optional[Path] = None) -> None:
        self.app_state = app_state
        self.session_id = session_id
        self._manager = app_state.session_manager
        self._tmux_name: Optional[str] = None
        self._job_id: Optional[str] = None
        self._state_dir: Optional[Path] = state_dir

    def bind_job(self, job_id: str) -> None:
        self._job_id = job_id

    def is_shutting_down(self) -> bool:
        return bool(getattr(self.app_state, "shutting_down", False))

    def state_dir(self) -> Optional[Path]:
        return self._state_dir if self._state_dir is not None else settings.get_state_dir()

    async def write_inflight(self, record: Any) -> None:
        await asyncio.to_thread(rotate_journal.write_record, record, self.state_dir())

    async def delete_inflight(self, job_id: str) -> None:
        await asyncio.to_thread(rotate_journal.delete_record, job_id, self.state_dir())

    async def poke_watcher(self) -> None:
        watcher = getattr(self.app_state, "attention_watcher", None)
        if watcher is None or not hasattr(watcher, "poke"):
            return
        info = await self._info()
        tmux = self._tmux_name or (info.tmux_session if info is not None else None) or self.session_id
        epoch = getattr(getattr(info, "session", None), "tmux_created_epoch", None) if info is not None else None
        key = f"{tmux}@{epoch}" if epoch else tmux
        watcher.poke(key)

    async def confirm_quiet_now(self) -> bool:
        if not await self.nothing_running():
            return False
        info = await self._info()
        return info is not None and await settled_at_empty_prompt(self._manager, info, settle=ROTATION_SETTLE_S)

    async def wake_held_deliveries(self) -> None:
        dispatcher = getattr(self.app_state, "crosstalk_dispatcher", None)
        info = await self._info()
        if dispatcher is None or info is None:
            return
        dispatcher.wake(str(info.session_uuid or info.session.id))

    async def notify_owner(self, text: str) -> bool:
        try:
            await agent_message.send(self._manager, self.session_id, text, app_state=self.app_state)
        except agent_message.AgentNotifyError as exc:
            logger.warning("session_rotate_notify_refused", session_id=self.session_id, reason=exc.message)
            return False
        return True

    async def _info(self) -> Any:
        info = await self._manager.get_session_info(self.session_id)
        if info is not None and info.tmux_session:
            self._tmux_name = info.tmux_session
        return info

    async def facts(self) -> Optional[SessionFacts]:
        remote = remote_target(self._manager, self.session_id) is not None
        info = await self._info()
        if info is None:
            return None
        conversation = None if remote else await self.conversation_id()
        return SessionFacts(
            family=info.agent_family, live=info.activity_status != STATUS_DEAD, remote=remote,
            tmux_name=info.tmux_session, working_dir=info.session.working_dir if info.session is not None else None,
            conversation_id=conversation, session_uuid=getattr(info, "session_uuid", None),
        )

    async def nothing_running(self) -> bool:
        if self._tmux_name is None:
            await self._info()
        return bool(self._tmux_name) and await nothing_running(self._manager, self._tmux_name)

    async def is_resting(self) -> bool:
        info = await self._info()
        return info is not None and info.activity_status in RESTING

    async def send(self, text: str, *, mode: str = SEND_HANDOFF_ASK) -> None:
        options = GateOptions(
            idle_only=True,
            fresh_dialog_check=True,
            require_empty_input=(mode == SEND_CLEAR),
            rotation_continue=(mode == SEND_POINTER),
            rotation_job=self._job_id,
        )
        try:
            await guarded_paste.paste_through_gates(self.app_state, self.session_id, text, options)
        except PasteRefused as refusal:
            raise SendRefused(refusal.code, refusal.message, refusal.nothing_landed) from refusal

    async def conversation_id(self) -> Optional[str]:
        if self._tmux_name is None:
            await self._info()
        if not self._tmux_name:
            return None
        return await asyncio.to_thread(self._manager.claude_uuid_for_tmux_name, self._tmux_name)

    async def transcript_path(self, conversation_id: str, working_dir: Optional[str]) -> Optional[Path]:
        from src.core.session_transcript_presence import conversation_presence  # noqa: PLC0415

        found = await asyncio.to_thread(conversation_presence, conversation_id, working_dir=working_dir)
        return found.path

    async def prompt_took(self, conversation_id: str, marker: str, working_dir: Optional[str]) -> bool:
        path = await self.transcript_path(conversation_id, working_dir)
        return path is not None and await asyncio.to_thread(_tail_has, path, marker)


def _tail_has(path: Path, marker: str) -> bool:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(0, size - MAX_TAIL_BYTES))
            return marker.encode("utf-8") in handle.read()
    except OSError as exc:
        logger.warning("session_rotate_tail_unreadable", path=str(path), error=str(exc))
        return False
