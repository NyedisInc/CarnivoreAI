
from typing import Any

from src.plugins.sdk import CplugDefinition, load_manifest, messaging


async def _start(app: Any, ctx: Any) -> None:
    await messaging.start(app)


async def _stop(app: Any, ctx: Any) -> None:
    await messaging.stop(app)


CPLUG = CplugDefinition(manifest=load_manifest(__file__), on_app_start=_start, on_app_stop=_stop)

__all__ = ["CPLUG"]
