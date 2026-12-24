
from __future__ import annotations

import time
from contextlib import closing
from typing import Any, Dict

from fastapi import Query

from src.plugins.sdk import CplugContext
from src.plugins.taskmanager import rules, service, slipped
from src.plugins.taskmanager.routes_common import Ctx, router, run_store


@router.get("/slipped")
async def get_slipped(list: str = Query(rules.ALL_LIST, max_length=200), ctx: CplugContext = Ctx) -> Dict[str, Any]:  # noqa: A002
    """The tasks that slipped through. Output: {items, truncated}. Raises: 400 for a bad list key (``rules.check_list_key``)."""
    key = rules.check_list_key(list)
    store = service.store(ctx)

    def read() -> Dict[str, Any]:
        with closing(store._read_connection()) as conn:
            return slipped.read(conn, key, time.time())

    return await run_store(read)
