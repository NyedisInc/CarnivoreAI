
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Tuple

from fastapi.responses import JSONResponse

from src.api import peer_auth
from src.api.session_crud_routes import build_owner_listing
from src.api.session_sleep_routes import _peer_asleep_rows
from src.core.computers import direction
from src.core.federation import peer_listing, peer_serve
from src.core.read_caches import peer_share

_REPLIES = peer_share.SharedAnswers(2.0, on_change=True)
_ROWS = peer_share.SharedAnswers(1.0, on_change=True)


async def peer_view(app_state: Any, include_swarm: bool = False) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    infos = await peer_listing.for_caller(await build_owner_listing(app_state), is_peer=True, open_db=peer_auth.open_db,
                                          include_swarm=include_swarm)
    rows = await asyncio.to_thread(lambda: [i.model_dump(mode="json") for i in infos])
    return rows, await _peer_asleep_rows(include_swarm=include_swarm)


async def peer_reply(app_state: Any, caller: Optional[str], include_swarm: bool, include_relayed: bool) -> bytes:
    withheld = bool(caller) and await asyncio.to_thread(peer_serve.withheld, peer_auth.open_db, caller)

    async def build() -> bytes:
        rows: List[Dict[str, Any]] = []
        asleep: List[Dict[str, Any]] = []
        if not withheld:
            rows, asleep = await _ROWS.get((app_state, include_swarm), lambda: peer_view(app_state, include_swarm))
        payload: Dict[str, Any] = {"list": rows, "asleep": asleep}
        if include_relayed:
            relayed = await asyncio.to_thread(peer_listing.relayed_for_peer, peer_auth.open_db, None,
                                              caller_install_id=caller, include_swarm=include_swarm)
            payload["relayed"] = await asyncio.to_thread(lambda: [i.model_dump(mode="json") for i in relayed])
        return await asyncio.to_thread(lambda: JSONResponse(payload).body)

    key = (app_state, caller, withheld, include_swarm, include_relayed, tuple(direction.one_way_ids()))
    return await _REPLIES.get(key, lambda: peer_share.READ_LANE.run(build))
