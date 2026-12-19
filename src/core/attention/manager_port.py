from __future__ import annotations

from datetime import datetime
from typing import Any, List, Mapping, MutableMapping, Optional, Protocol

from src.core.auto_sleep.read_times import ReadTimeLog
from src.models import SessionInfo, Toast
from src.models.notifications import ToastDetail


class _BackendRegistry(Protocol):

    backends: Mapping[str, Any]
    sessions: Mapping[str, Any]

    def listable_ids(self) -> List[str]:
        pass


class _HookTokens(Protocol):

    def name_for(self, session_id: str) -> Optional[str]:
        pass


class _UnreadStore(Protocol):

    read_times: ReadTimeLog

    def set_flag(self, tmux_name: Optional[str], field_name: str, value: bool, epoch: Optional[int] = None) -> None:
        pass


class _ToastInbox(Protocol):

    def ack(self, session_id: str, toast_id: str, reason: str) -> bool:
        pass

    def describe(self, session_id: str, toast_id: str, detail: Optional[ToastDetail]) -> Optional[Toast]:
        pass


class _StartupGateLedger(Protocol):

    def record_hook(self, tmux_name: Optional[str], *, epoch: Optional[int] = None, now: Optional[datetime] = None) -> None:
        pass


class SideEffectsManager(Protocol):

    _registry: _BackendRegistry
    hook_tokens: _HookTokens
    _instance_epochs: MutableMapping[str, int]
    _unread_store: _UnreadStore
    _toast_inbox: _ToastInbox
    _startup_gate_ledger: _StartupGateLedger

    def _unread_epoch(self, tmux_name: Optional[str]) -> Optional[int]:
        pass

    def record_claude_lifecycle_event(
        self, session_id: str, event_kind: str, payload: dict, *, uuid_source: str = ..., tmux_name: Optional[str] = None,
    ) -> Any:
        pass

    def auto_ack_toasts(self, session_id: str, event_kind: str, cutoff: Optional[datetime] = None) -> list[str]:
        pass

    def _persist_work_stamp(
        self, session_id: str, tmux_name: Optional[str], kind: Optional[str], *,
        at: Optional[str] = None, throttle_key: Optional[str] = None,
    ) -> bool:
        pass

    def _persist_settled_activity_state(
        self, tmux_name: Optional[str], state: Optional[str], tmux_created_epoch: Optional[int],
    ) -> None:
        pass


class AttentionManager(SideEffectsManager, Protocol):

    def _is_unread(self, tmux_name: Optional[str], epoch: Optional[int] = None, row_id: Optional[int] = None) -> bool:
        pass

    def record_toast(
        self, session_id: str, kind: str, title: str, body: Optional[str] = None, *, notify_type: Optional[str] = None,
    ) -> Toast:
        pass

    def notification_policy_stamp(self, session_id: str) -> Any:
        pass

    async def get_session_info(self, session_id: Optional[str] = None) -> Optional[SessionInfo]:
        pass
