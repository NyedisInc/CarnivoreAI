
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from fastapi import HTTPException

from src.plugins.save.offload import constants as C
from src.plugins.sdk import vault_sources

PLUGIN_ID = "save"

DISABLED_DETAIL = "offloading is switched off: nothing is moved out of the projects folder. turn it on in the conversation backups settings."


def enabled_in(settings: Mapping[str, Any]) -> bool:
    return settings.get(C.OFFLOAD_SETTING) is True


def is_enabled(state_dir: Path) -> bool:
    return enabled_in(vault_sources.plugin_settings(state_dir, PLUGIN_ID))


def require_enabled(state_dir: Path) -> None:
    if not is_enabled(state_dir):
        raise HTTPException(status_code=409, detail={"code": C.CODE_OFFLOAD_DISABLED, "detail": DISABLED_DETAIL, "reasons": [], "stuck": []})


AGENT_DAILY_DISABLED_DETAIL = "the daily offload of agent-made sessions is switched off. turn it on in the conversation backups settings."


def agent_daily_in(settings: Mapping[str, Any]) -> bool:
    return settings.get(C.AGENT_DAILY_SETTING) is True


def agent_daily_enabled(state_dir: Path) -> bool:
    return agent_daily_in(vault_sources.plugin_settings(state_dir, PLUGIN_ID))


def require_agent_daily(state_dir: Path) -> None:
    if not agent_daily_enabled(state_dir):
        raise HTTPException(status_code=409, detail={"code": C.CODE_AGENT_DAILY_DISABLED, "detail": AGENT_DAILY_DISABLED_DETAIL, "reasons": [], "stuck": []})


IDLE_DAILY_DISABLED_DETAIL = "the daily offload of sessions idle 30 days or more is switched off. turn it on in the conversation backups settings."


def idle_daily_in(settings: Mapping[str, Any]) -> bool:
    return settings.get(C.IDLE_DAILY_SETTING) is True


def idle_daily_enabled(state_dir: Path) -> bool:
    return idle_daily_in(vault_sources.plugin_settings(state_dir, PLUGIN_ID))


def require_idle_daily(state_dir: Path) -> None:
    if not idle_daily_enabled(state_dir):
        raise HTTPException(status_code=409, detail={"code": C.CODE_IDLE_DAILY_DISABLED, "detail": IDLE_DAILY_DISABLED_DETAIL, "reasons": [], "stuck": []})
