
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from src.core.mcp.attachment_probe import store
from src.plugins.host import developer_mode

router = APIRouter(prefix="/dev/attachment-probe", tags=["dev"])

_RASTER = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))


def _sniff(head: bytes) -> str:
    return next((mime for magic, mime in _RASTER if head.startswith(magic)), "application/octet-stream")


@router.get("/{ticket}")
async def probe_file(ticket: str) -> FileResponse:
    """Serve one kept probe file. Inputs: ticket (signed). Output: the file. Raises: HTTPException 404."""
    key = store.key_for(ticket) if developer_mode.is_on() else None
    path = store.stored(key) if key else None
    if path is None:
        raise HTTPException(status_code=404, detail="not found")
    with path.open("rb") as fh:
        mime = _sniff(fh.read(8))
    disposition = "inline" if mime != "application/octet-stream" else "attachment"
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif"}.get(mime, ".bin")
    return FileResponse(path, media_type=mime, headers={
        "Content-Disposition": f'{disposition}; filename="probe-{key[:8]}{ext}"',
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"})
