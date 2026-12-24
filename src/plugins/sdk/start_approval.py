
from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from src.core.approvals.bounds import one_line

SHOWN_CHARS = 2000


def needed() -> bool:
    from src.core.mcp import beast_mode  # noqa: PLC0415

    return not beast_mode.approval_skip("session_create")


def ask(asker: str, summary: str, shown: Dict[str, Any], run: Callable[[], Awaitable[Any]], key: str) -> None:
    from src.core.mcp import pending  # noqa: PLC0415
    from src.core.mcp.approvals.cut import cut  # noqa: PLC0415
    from src.core.mcp.common import _ok  # noqa: PLC0415

    async def execute() -> Dict[str, Any]:
        return _ok({"outcome": await run()})

    pending.get_store().create(
        caller_session_id=asker, caller_tmux=asker, target_session_id="", target_tmux="", action="session_create",
        args_summary=one_line(summary), execute=execute, args={k: cut(v, SHOWN_CHARS) for k, v in shown.items()},
        dedupe_key=key, supersede=True)
