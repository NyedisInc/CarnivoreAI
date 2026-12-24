
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_osr_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_osr_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ruff: noqa: E402
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import one_shot_routes
from src.api.auth import require_auth
from src.core.approvals import dialog_gate
from src.core.session_startup_gate import GATE_READY
from src.core.session_status import STATUS_IDLE
from src.core.tmux_listing import TmuxListing
from src.models import Session, SessionInfo


TMUX_NAME = "cloude_one_shot_demo"
CREATED_ID = "ses_one_shot"
ADOPTED_ID = f"adopted:{TMUX_NAME}"

CODEX_PANE_COMMAND = "node"
SHELL_PANE_COMMAND = "zsh"


class FakeBackend:

    def __init__(
        self,
        *,
        pane_command: Optional[str] = CODEX_PANE_COMMAND,
        pane_dead: Optional[str] = "0",
        listing_ok: bool = True,
        raises: Optional[Exception] = None,
    ) -> None:
        self.tmux_session = TMUX_NAME
        self._pane_command = pane_command
        self._pane_dead = pane_dead
        self._listing_ok = listing_ok
        self._raises = raises
        self.pastes: List[str] = []
        self.listings = 0

    def list_pane_status_all(self) -> TmuxListing:
        self.listings += 1
        if not self._listing_ok:
            return TmuxListing(ok=False, reason="no_server")
        return TmuxListing.answered(
            [
                {
                    "name": TMUX_NAME,
                    "pane_dead": self._pane_dead,
                    "pane_current_command": self._pane_command,
                    "pid": 4321,
                    "status": "running",
                    "created_at_epoch": 1755000000,
                }
            ]
        )

    async def paste_and_submit(self, text: str, gate: Any = None, family: Any = None) -> None:
        if gate is not None:
            await gate()
        if self._raises is not None:
            raise self._raises
        self.pastes.append(text)


@pytest.fixture
def clear_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    async def capture(_manager: Any, _tmux_name: str) -> str:
        return "> \n"

    monkeypatch.setattr(dialog_gate, "_default_capture", capture)


class FakeRegistry:

    def __init__(self, sessions: Dict[str, Any], backends: Dict[str, Any]) -> None:
        self._sessions = sessions
        self._backends = backends

    def get_session(self, session_id: str) -> Optional[Any]:
        return self._sessions.get(session_id)

    def get_backend(self, session_id: str) -> Optional[Any]:
        return self._backends.get(session_id)


class FakeInfo:

    def __init__(
        self, activity_status: Optional[str], startup_gate: Optional[str],
        agent_type: Optional[str] = "codex", agent_family: Optional[str] = "codex",
    ) -> None:
        self.tmux_session = TMUX_NAME
        self.activity_status = activity_status
        self.startup_gate = startup_gate
        self.agent_type = agent_type
        self.agent_family = agent_family
        self.agent_family_source: Optional[str] = None
        self.claude_session_uuid: Optional[str] = None
        self.label: Optional[str] = None


class FakeManager:

    def __init__(
        self, info: Optional[FakeInfo], later: Optional[FakeInfo] = None
    ) -> None:
        self._info = info
        self._later = later
        self.info_calls = 0

    async def get_session_info(
        self, session_id: Optional[str] = None
    ) -> Optional[FakeInfo]:
        self.info_calls += 1
        if self._later is not None and self.info_calls > 1:
            return self._later
        return self._info


def _session(session_id: str, *, agent_type: Optional[str] = "codex") -> Session:
    return Session(
        id=session_id,
        working_dir=str(Path(tempfile.gettempdir())),
        tmux_session=TMUX_NAME,
        agent_type=agent_type,
    )


def _client(
    *,
    session_id: str = CREATED_ID,
    backend: Optional[FakeBackend] = None,
    agent_type: Optional[str] = "codex",
    memory_agent_type: Any = "same",
    activity_status: Optional[str] = STATUS_IDLE,
    startup_gate: Optional[str] = GATE_READY,
    info: Optional[FakeInfo] = None,
    no_info: bool = False,
    register_backend: bool = True,
    later_info: Optional[FakeInfo] = None,
) -> tuple:
    backend = backend or FakeBackend()
    app = FastAPI()
    app.include_router(one_shot_routes.router)
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}

    class _Services:
        registry = FakeRegistry(
            {session_id: _session(
                session_id, agent_type=agent_type if memory_agent_type == "same" else memory_agent_type)},
            {session_id: backend} if register_backend else {},
        )

    if no_info:
        resolved = None
    else:
        resolved = info or FakeInfo(activity_status, startup_gate, agent_type)

    app.state.services = _Services()
    app.state.session_manager = FakeManager(resolved, later_info)
    return TestClient(app), backend
