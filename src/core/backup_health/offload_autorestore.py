
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

import structlog
from starlette.concurrency import run_in_threadpool

from src.core.backup_health import offload_guard
from src.plugins.sdk import offload_restore

logger = structlog.get_logger()


@dataclass(frozen=True)
class AutoRestore:

    attempted: bool
    ok: bool
    detail: str = ""

    def refusal_detail(self, base: str) -> str:
        return f"{base} (automatic restore failed: {self.detail})" if self.attempted and self.detail else base


NOT_ATTEMPTED = AutoRestore(False, False)


def restore_blocking(conversation_id: Optional[str]) -> AutoRestore:
    info = offload_guard.lookup(conversation_id)
    if info is None or info.unreadable:
        return NOT_ATTEMPTED
    port = offload_restore.get()
    if port is None:
        return NOT_ATTEMPTED
    result = port.restore_conversation(info.conversation_id)
    logger.info("offload_autorestore", conversation_id=info.conversation_id, ok=result.ok, status=result.status)
    return AutoRestore(True, result.ok, "" if result.ok else (result.detail or result.status))


async def restore(conversation_id: Optional[str]) -> AutoRestore:
    return await run_in_threadpool(restore_blocking, conversation_id)


async def respawn_restoring(respawn: Callable[[], Awaitable[Dict[str, Any]]],
                            conversation_of: Callable[[Dict[str, Any]], Awaitable[Optional[str]]]) -> Tuple[Dict[str, Any], AutoRestore]:
    from src.core.session_respawn import RESPAWN_OFFLOADED  # noqa: PLC0415

    result = await respawn()
    if result.get("kind") != RESPAWN_OFFLOADED:
        return result, NOT_ATTEMPTED
    auto = await restore(await conversation_of(result))
    if auto.ok:
        result = await respawn()
    return result, auto
