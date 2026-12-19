
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import secrets
import time
from typing import Any, Optional

import structlog

from src.core.mcp.attachment_probe import fetch, pngs, store
from src.core.mcp.caller import AgentCaller
from src.core.mcp.common import ToolError, _ok
from src.plugins.host import developer_mode

logger = structlog.get_logger()

NAME = "attachment_probe"
MAX_FILES = 10
CEILING_BYTES = 256 * 1024 * 1024
FETCH_TIMEOUT_S = 120.0
REFETCH_OFFSETS_S = (60, 300, 900)
MAX_PENDING_REFETCH = 40
_MAX_FIELD = 200
ECHOES = ("text", "image_small", "image_large", "resource_link", "signed_link")
_pending: set = set()

DESCRIPTION = ("Probe only (developer mode): receives files from ChatGPT and reports what arrived: each file's id, type, name, the link's "
               "host and lifetime, size and sha256. echo picks the answer form: text, image_small, image_large, resource_link or signed_link.")
PROPERTIES = {
    "files": {"type": "array", "maxItems": MAX_FILES, "items": {
        "type": "object",
        "properties": {"download_url": {"type": "string"}, "file_id": {"type": "string"},
                       "mime_type": {"type": "string"}, "file_name": {"type": "string"}},
        "required": ["download_url", "file_id"], "additionalProperties": False}},
    "echo": {"type": "string", "enum": list(ECHOES)},
}
REQUIRED = ["files"]
META = {"openai/fileParams": ["files"]}


def hidden_reason(caller: Optional[AgentCaller], name: str) -> str:
    if name != NAME or developer_mode.is_on():
        return ""
    return f"{NAME} is a developer-mode probe and developer mode is off"


def _text(entry: dict, key: str, required: bool) -> str:
    value = entry.get(key)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value):
        raise ToolError(f"files[].{key} must be a string")
    return value[:_MAX_FIELD] if key != "download_url" else value


def _files(args: dict) -> list:
    files = args.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        raise ToolError(f"files must be a list of 1 to {MAX_FILES} file objects")
    out = []
    for entry in files:
        if not isinstance(entry, dict):
            raise ToolError("each file must be an object")
        out.append({k: _text(entry, k, k in ("download_url", "file_id")) for k in ("download_url", "file_id", "mime_type", "file_name")})
    return out


async def _one(entry: dict, arrived: float) -> dict:
    part = store.part_path(secrets.token_hex(8))
    if store.has_room():
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as sink:
            outcome = await fetch.fetch(entry["download_url"], ceiling=CEILING_BYTES, timeout_s=FETCH_TIMEOUT_S, sink=sink)
    else:
        outcome = await fetch.fetch(entry["download_url"], ceiling=CEILING_BYTES, timeout_s=FETCH_TIMEOUT_S)
    key = ""
    if outcome.sha256 and not outcome.over_ceiling and not outcome.error and part.exists():
        key = store.keep(part, outcome.sha256)
    else:
        part.unlink(missing_ok=True)
    row = {"kind": "fetch", "file_id": entry["file_id"], "mime_type": entry["mime_type"], "file_name": entry["file_name"],
           "url": fetch.url_shape(entry["download_url"]), "arrived_at": round(arrived, 3), "status": outcome.status,
           "content_type": outcome.content_type, "content_length": outcome.content_length, "bytes_read": outcome.bytes_read,
           "sha256": outcome.sha256, "duration_ms": outcome.duration_ms, "redirects": outcome.redirects,
           "redirect_hosts": outcome.hosts[1:], "error": outcome.error, "over_ceiling": outcome.over_ceiling, "stored": bool(key)}
    store.record(row)
    logger.info("attachment_probe_fetch", **{k: v for k, v in row.items() if k != "kind"})
    return {**row, "key": key}


async def _refetch(url: str, file_id: str, arrived: float) -> None:
    for offset in REFETCH_OFFSETS_S:
        await asyncio.sleep(max(0.0, arrived + offset - time.time()))
        outcome = await fetch.fetch(url, ceiling=0, timeout_s=30.0, read_body=False)
        row = {"kind": "refetch", "file_id": file_id, "offset_s": offset, "status": outcome.status, "error": outcome.error,
               "duration_ms": outcome.duration_ms}
        store.record(row)
        logger.info("attachment_probe_refetch", **{k: v for k, v in row.items() if k != "kind"})


def _schedule(url: str, file_id: str, arrived: float) -> bool:
    if len(_pending) >= MAX_PENDING_REFETCH:
        store.record({"kind": "refetch_skipped", "file_id": file_id})
        return False
    task = asyncio.get_running_loop().create_task(_refetch(url, file_id, arrived))
    _pending.add(task)
    task.add_done_callback(_pending.discard)
    return True


def _link_key(rows: list) -> tuple:
    for row in rows:
        if row["key"]:
            return row["key"], row["file_name"] or row["file_id"], row["mime_type"] or "application/octet-stream", row["bytes_read"]
    data = pngs.noise_png(*pngs.SMALL)
    part = store.part_path(secrets.token_hex(8))
    part.write_bytes(data)
    return store.keep(part, hashlib.sha256(data).hexdigest()), "probe-small.png", "image/png", len(data)


async def attachment_probe(manager: Any, caller: AgentCaller, args: dict) -> dict:
    if (why := hidden_reason(caller, NAME)):
        raise ToolError(why)
    echo = args.get("echo", "text")
    if echo not in ECHOES:
        raise ToolError(f"echo must be one of {', '.join(ECHOES)}")
    files = _files(args)
    arrived = time.time()
    rows = list(await asyncio.gather(*(_one(f, arrived) for f in files)))
    scheduled = [_schedule(f["download_url"], f["file_id"], arrived) for f in files]
    summary = {"echo": echo, "refetch_offsets_s": list(REFETCH_OFFSETS_S), "refetch_scheduled": scheduled,
               "files": [{k: v for k, v in r.items() if k != "key"} for r in rows]}
    if echo in ("image_small", "image_large"):
        data = pngs.noise_png(*(pngs.SMALL if echo == "image_small" else pngs.LARGE))
        summary["image_bytes"] = len(data)
        return {"content": _ok(summary)["content"] + [{"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/png"}]}
    if echo in ("resource_link", "signed_link"):
        key, name, mime, size = _link_key(rows)
        url = store.link(key)
        summary["link_ttl_s"] = store.LINK_TTL_S
        if not url:
            summary["link_error"] = "the call's origin is unknown, so no link could be made"
            return _ok(summary)
        if echo == "signed_link":
            summary["link"] = url
            return _ok(summary)
        return {"content": _ok(summary)["content"] + [{"type": "resource_link", "uri": url, "name": name, "mimeType": mime, "size": size}]}
    return _ok(summary)


TOOLS = {NAME: (DESCRIPTION, PROPERTIES, REQUIRED, attachment_probe)}
