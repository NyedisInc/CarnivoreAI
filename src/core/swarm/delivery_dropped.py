
from __future__ import annotations

import asyncio
import time
from typing import Any, Optional, Set, Tuple

import structlog

logger = structlog.get_logger()

REF_PREFIX = "delivery_dropped:"
EXPIRED = "expired"
REFUSED = "refused"
_WHY = {
    EXPIRED: "it waited {wait}for the session to be free (something was in its input box, or a dialog was open) and was dropped",
    REFUSED: "the session refused it and it was dropped",
}
_AGAIN = "nothing was pasted. send it again when {who} is free."
_CHECK = "part of it may have reached the session, so check {who}'s session first: the text may be in its input box or may already have been delivered."

class Deadline(float):

    window_s: float

    def __new__(cls, at: float, window_s: float) -> "Deadline":
        obj = super().__new__(cls, at)
        obj.window_s = window_s
        return obj


def window_of(deadline: float) -> Optional[float]:
    return deadline.window_s if isinstance(deadline, Deadline) else None


_tasks: Set["asyncio.Task[None]"] = set()


def announce(args: Tuple[Any, ...], reason: str, code: Optional[str] = None, window_s: Optional[float] = None) -> None:
    _app_state, agent_id, _text, source, authority = args[0], args[1], args[2], args[3], args[4]
    from src.core.sessions.guarded_paste import NOTHING_PASTED_CODES  # noqa: PLC0415

    pasted_maybe = reason == REFUSED and code not in NOTHING_PASTED_CODES
    log = logger.info if reason == EXPIRED else logger.warning
    log("swarm_delivery_expired" if reason == EXPIRED else "swarm_delivery_dropped", agent_id=agent_id, source=source, code=code)
    task = asyncio.get_running_loop().create_task(_post(int(agent_id), str(authority), str(source), reason, window_s, pasted_maybe))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _minutes(window_s: Optional[float]) -> str:
    if not window_s or window_s <= 0:
        return ""
    minutes = max(1, round(window_s / 60))
    return f"{minutes} minute{'' if minutes == 1 else 's'} "


async def _post(agent_id: int, authority: str, source: str, reason: str, window_s: Optional[float] = None,
                pasted_maybe: bool = False) -> None:
    from src.core.swarm import body, push, store, thread_port

    port = thread_port.get()
    if port is None:
        return
    try:
        agent = await body.run_db(lambda c: store.get_agent(c, agent_id))
        if agent is None:
            return
        key = agent["thread_key"]
        if authority != "owner" and agent["parent_id"] is not None:
            parent = await body.run_db(lambda c: store.get_agent(c, agent["parent_id"]))
            key = parent["thread_key"] if parent else key
        who = agent["display_name"]
        whose = "your message to" if authority == "owner" else f"a {source.replace('_', ' ')} for"
        await port.post_card(key, "info", "message not delivered", f"{whose} {who} was not delivered: {_WHY[reason].format(wait=_minutes(window_s))}. {(_CHECK if pasted_maybe else _AGAIN).format(who=who)}",
                             f"{REF_PREFIX}{agent_id}:{int(time.time())}")
        await asyncio.to_thread(push.notify_thread, key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("swarm_delivery_dropped_card_failed", agent_id=agent_id, error_type=type(exc).__name__)
