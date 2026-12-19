
from __future__ import annotations

import asyncio
from typing import Callable, Iterable, Optional

from src.core.app_alerts import constants as AK
from src.core.app_alerts import service

KEY_PREFIX: str = "session_chat.waiting."
TITLE_KEY: str = "app_alert.session_chat.waiting.title"
DETAIL_KEY: str = "app_alert.session_chat.waiting.detail"
OPEN_KEY: str = "app_alert.session_chat.waiting.open"
CHAT_LINK: str = "#chat/"


def key_of(row_id: str) -> str:
    return KEY_PREFIX + row_id


async def raise_waiting(row_id: str, session_uuid: str, label: Optional[str]) -> bool:
    row = await asyncio.to_thread(
        lambda: service.raise_alert(key_of(row_id), source="sessions", severity=AK.SEV_WARN, title_key=TITLE_KEY, detail_key=DETAIL_KEY,
                                    params={"session": label or session_uuid[:8]}, sticky=False, auto_resolve=True,
                                    actions=[{"id": "open_chat", "label_key": OPEN_KEY, "href": CHAT_LINK + session_uuid}]))
    return row is not None


async def is_open(row_id: str) -> bool:
    return await asyncio.to_thread(service.is_open, key_of(row_id))


async def withdraw(row_id: str) -> bool:
    result = await asyncio.to_thread(service.resolve_checked, key_of(row_id))
    return result.ok and bool(result.rows)


async def withdraw_stale(waiting_ids: Iterable[str]) -> None:
    keep = set(waiting_ids)
    only: Callable[[str], bool] = lambda row_id: row_id not in keep  # noqa: E731
    await asyncio.to_thread(service.resolve_prefix_checked, KEY_PREFIX, only=only)
