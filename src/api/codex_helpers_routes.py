
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request

from src.api.auth import require_auth
from src.api.error_response import api_error
from src.config import settings
from src.core.codex_helpers import constants as K
from src.core.codex_helpers import runtime, update
from src.core.launch_profiles import codex_setup
from src.core.provider_setup import install_session

router = APIRouter(prefix="/agents/codex", tags=["codex-helpers"], dependencies=[Depends(require_auth)])


@router.get("/helpers")
async def get_codex_helpers() -> Dict[str, Any]:
    """The last Codex helper check, with no I/O. Output: {armed, check}.

    ``armed`` is false before the server's boot wired the check. ``check`` carries verdict (ok, blocked, host_failed,
    not_applicable), version, binary, unapproved helper names, each helper's flag, the handshake and ``text`` (the
    readable reason when failing), or is null when nothing was checked yet.
    Example: GET /agents/codex/helpers -> {"armed": true, "check": {"verdict": "blocked", ...}}
    """
    return runtime.status()


@router.post("/helpers/check")
async def check_codex_helpers() -> Dict[str, Any]:
    """Measure the installed Codex now, off the event loop (at most a few seconds). Output: {armed, check}.

    Read only: it reads quarantine flags and sends the code-mode host one handshake; it never changes the install. A
    failing verdict raises the version's alert, a passing one resolves it.
    Example: POST /agents/codex/helpers/check -> {"armed": true, "check": {"verdict": "ok", ...}}
    """
    await asyncio.to_thread(runtime.check_now, force=True)
    return runtime.status()


@router.get("/update")
async def get_codex_update(force: bool = False) -> Dict[str, Any]:
    """Is a newer codex out (a Homebrew cask, or the npm package)? Off the loop; asked at most once an hour unless ``force``.

    Output: {applicable, update_available, installed, latest, error}; ``applicable`` is false for any install that is
    neither a Homebrew cask nor an npm global install (or an npm prefix this account cannot write: ``error`` says why), and
    ``update_available`` is null when brew or npm could not say (``error`` says why).
    Example: GET /agents/codex/update -> {"applicable": true, "update_available": true, "installed": "0.173.0", "latest": "0.174.0"}
    """
    status = await asyncio.to_thread(update.status, runtime.installed_binary(), force=force)
    return status.to_dict()


@router.post("/update")
async def post_codex_update() -> Dict[str, Any]:
    """Upgrade codex (the Homebrew cask, or an npm install after a staged copy passed its checks), then check the new version and repair its helpers if they stall.

    Output: {outcome, old_version, new_version, repaired, kept_at, verdict, detail, restart_open_sessions}; outcome ``current``
    means the newest version was already there and nothing was installed; ``not_applicable`` for any install
    that is neither. Open Codex sessions keep the old version until they restart. 409 ``codex_update_running``
    while another upgrade runs; 502 ``codex_update_failed`` (with brew's text) when brew failed.
    Example: POST /agents/codex/update -> {"outcome": "updated", "old_version": "0.173.0", "new_version": "0.174.0", ...}
    """
    try:
        result = await asyncio.to_thread(update.upgrade, runtime.installed_binary())
    except update.UpdateBusy as exc:
        raise api_error(409, K.UPDATE_RUNNING_CODE, exc) from exc
    if result.outcome == update.FAILED:
        raise HTTPException(status_code=502, detail={"code": K.UPDATE_FAILED_CODE, "detail": result.detail})
    return result.to_dict()


def _config_path() -> Path:
    return Path(settings.auth_config_file).expanduser()


@router.get("/setup")
async def get_codex_setup(request: Request) -> Dict[str, Any]:
    """Check whether Codex is installed, its install command, and whether basic + YOLO launch profiles exist (#3501)."""
    manager = getattr(request.app.state, "session_manager", None)
    return await asyncio.to_thread(codex_setup.codex_setup_status, _config_path(), manager=manager)


@router.post("/setup-profiles")
async def post_codex_setup_profiles() -> Dict[str, Any]:
    """Ensure basic and YOLO Codex launch profiles exist when Codex is installed (#3501)."""
    result = await asyncio.to_thread(codex_setup.ensure_codex_profiles, _config_path())
    return result.to_dict()


@router.post("/install")
async def post_codex_install(request: Request) -> Dict[str, Any]:
    """Open a terminal pane that runs the server-selected Codex install command and adds launch profiles when done (#3501).

    If Codex is already installed, ensures the basic and YOLO launch profiles immediately without spawning a terminal.
    If an install terminal is already open, answers 409 ``codex_install_in_progress`` with its ``session_id``.
    """
    config_path = _config_path()
    command = await asyncio.to_thread(codex_setup.recommended_codex_install_command)
    existing_check = await asyncio.to_thread(codex_setup.ensure_codex_profiles, config_path)
    if existing_check.installed:
        return {
            "already_installed": True,
            "session_id": None,
            "tmux_session": None,
            "command": command,
            "created": list(existing_check.created),
            "profiles_ready": existing_check.profiles_ready,
        }

    manager = request.app.state.session_manager
    live = codex_setup.live_codex_install_session(manager)
    if live is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "codex_install_in_progress",
                "detail": "a codex install terminal is already running",
                "session_id": live[0],
                "tmux_session": live[1],
            },
        )

    session = await install_session.open_install_session(manager, request.app.state, codex_setup.CODEX_INSTALL_KIND)
    codex_setup.start_install_watcher(session.id, config_path, manager)
    return {
        "already_installed": False,
        "session_id": session.id,
        "tmux_session": getattr(session, "tmux_session", None),
        "command": command,
        "created": [],
        "profiles_ready": False,
    }
