
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from src.core.boot.steps import BootStep

if TYPE_CHECKING:
    from src.core.boot.context import BootContext


def _start(ctx: "BootContext") -> None:
    from src.config import settings
    from src.core.agy.install import install
    from src.core.agy.profile import ensure_agy_profile

    state_dir = ctx.state_dir()

    def run() -> None:
        install(state_dir)
        ensure_agy_profile(Path(settings.auth_config_file).expanduser(), state_dir)

    ctx.app.state.agy_boot_task = asyncio.get_running_loop().create_task(asyncio.to_thread(run))


def steps() -> list[BootStep]:
    return [BootStep(name="agy_boot", order=616, start=_start)]
