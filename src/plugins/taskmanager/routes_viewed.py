
from __future__ import annotations

import json
import time
from contextlib import closing
from typing import Any, Dict, List, Literal, Set

from pydantic import BaseModel, ConfigDict, Field

from src.plugins.sdk import CplugContext, work
from src.plugins.taskmanager import service, viewed
from src.plugins.taskmanager.rules import OWNER_ROLE, TaskManagerNotFound
from src.plugins.taskmanager.routes_common import Ctx, router, run_store
from src.plugins.taskmanager.wire import MSG_COLS, message_dict


class ViewedBody(BaseModel):
    """One open: the kind and its ref (checked by ``viewed.check_ref``, so a bad ref is the plugin's 400 and not a 422)."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["board", "file"]
    ref: str = Field(max_length=viewed.MAX_REF)


def _lists_naming(conn: Any, kind: str, ref: str) -> Set[str]:
    needle = ref.split("@", 1)[0] if kind == viewed.BOARD else ref
    candidates = conn.execute(f"SELECT {MSG_COLS} FROM work_messages WHERE parts LIKE ? ESCAPE '\\'", (f"%{viewed.like_escape(needle)}%",)).fetchall()
    item_ids = {m["item_id"] for m in candidates if any(e["kind"] == kind and e["ref"] == ref for e in viewed.entries([message_dict(m)]))}
    if not item_ids:
        return set()
    rows = conn.execute("SELECT list_key FROM work_items WHERE deleted = 0 AND id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(item_ids)),)).fetchall()
    return {r["list_key"] for r in rows}


@router.get("/items/{item_id}/attachments")
async def item_attachments(item_id: int, ctx: CplugContext = Ctx) -> Dict[str, Any]:
    """Every board card, file and artifact page of one task with the owner's open state. Output: {item, attached, entries}, newest first. 404 for an unknown task."""
    store = service.store(ctx)

    def read() -> Dict[str, Any]:
        thread = store.item(item_id)["thread"]
        with closing(store._read_connection()) as conn:
            seen, when = viewed.seen_refs(conn), viewed.viewed_at_of(conn)
        found = [{**e, "viewed": e["author"] == OWNER_ROLE or (e["kind"], e["ref"]) in seen, "viewed_at": when.get((e["kind"], e["ref"]))}
                 for e in viewed.entries(thread)]
        return {"item": item_id, "attached": viewed.wire(thread, seen), "entries": list(reversed(found))}

    return await run_store(read)


@router.post("/viewed")
async def mark_viewed(body: ViewedBody, ctx: CplugContext = Ctx) -> Dict[str, Any]:
    """Record that the owner opened a board revision or a file, then name every list that carries it. Output: {kind, ref, viewed_at, lists}."""
    ref = viewed.check_ref(body.kind, body.ref)
    store = service.store(ctx)

    def write() -> Dict[str, Any]:
        with closing(store._read_connection()) as conn:
            keys = _lists_naming(conn, body.kind, ref)
        if not keys:
            raise TaskManagerNotFound(f"no Task Manager item carries the {body.kind} {ref}")
        with closing(store._read_connection()) as conn:
            already = viewed.opened_at(conn, OWNER_ROLE, body.kind, ref)
        if already is not None:
            return {"kind": body.kind, "ref": ref, "viewed_at": already, "lists": sorted(keys)}
        now = time.time()
        touched: Set[str] = set(keys)
        with work.write_tx(store.storage.connect, touched, lambda key: ctx.notify("list", key)) as conn:
            viewed.mark(conn, OWNER_ROLE, body.kind, ref, now)
        lists: List[str] = sorted(keys)
        return {"kind": body.kind, "ref": ref, "viewed_at": now, "lists": lists}

    return await run_store(write)
