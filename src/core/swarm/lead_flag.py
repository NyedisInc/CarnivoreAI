
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Dict, Mapping

import structlog

from src.config import settings
from src.config.lead_lockdown import LEAD_LOCKDOWN_KEY
from src.core import config_writer
from src.core.swarm import lead_tools

logger = structlog.get_logger()


class UnknownFlagValueError(ValueError):
    pass


def status() -> Dict[str, Dict[str, str]]:
    return {"modes": lead_tools._modes()}


async def set_modes(changes: Mapping[str, str]) -> Dict[str, Dict[str, str]]:
    bad = [f"{r}={m}" for r, m in changes.items() if r not in lead_tools.FLAG_RANKS or m not in lead_tools.MODES]
    if bad:
        raise UnknownFlagValueError(f"unknown rank or mode: {', '.join(bad)}")

    def mutate(doc: dict) -> dict:
        block = doc.get(LEAD_LOCKDOWN_KEY)
        block = dict(block) if isinstance(block, dict) else {}
        block.update(changes)
        return {**doc, LEAD_LOCKDOWN_KEY: block}

    if changes:
        await asyncio.to_thread(config_writer.commit, Path(settings.auth_config_file).expanduser(), mutate)
        settings.drop_auth_config_cache()
        logger.info("lead_lockdown_flag_changed", **{r: m for r, m in changes.items()})
    return await asyncio.to_thread(status)
