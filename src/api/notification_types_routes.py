
from __future__ import annotations

import base64
import dataclasses
import os
import platform
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from src.api.auth import require_auth
from src.config import settings
from src.core.notifications import kind_specs, types
from src.core.notify_caps.limiter import LIMITER
from src.core.notify_media import store as media_store
from src.core.notifications.cards.build import build_card
from src.core.notifications.sources import toast as toast_source
from src.core.notifications.styles import effective_style
from src.plugins.sdk import signed_links

router = APIRouter(prefix="/notifications", tags=["notifications"], dependencies=[Depends(require_auth)])
stream_router = APIRouter(prefix="/notifications", tags=["notifications"])

STREAM_TICKET_LABEL = "notify-media-stream-v1"
STREAM_TICKET_TTL_S = 300
DOWNLOAD_TICKET_LABEL = "notify-media-download-v1"
DOWNLOAD_TICKET_TTL_S = 120
_SAFE_NAME_RX = re.compile(r"[^\w.\- ()]+")


def _field_view(field: kind_specs.FieldSpec) -> Dict[str, Any]:
    return {"name": field.name, "type": field.type, "required": field.required, "choices": list(field.choices)}


def _type_view(row: types.NotifyType) -> Dict[str, Any]:
    d = row.defaults
    return {
        "id": row.id,
        "family": row.family,
        "label_key": row.label_key,
        "description_key": row.description_key,
        "source": row.source,
        "defaults": {
            "screen": d.screen,
            "seed": d.seed,
            "outside_locked_off": d.outside_locked_off,
            "passes_quiet_hours": d.passes_quiet_hours,
            "screen_surface": d.screen_surface,
        },
        "seed_excluded_kinds": list(row.seed_excluded_kinds),
        "hidden": row.id in types.DEV_ONLY and not settings.dev_shape_alerts,
    }


def _kind_view(spec: kind_specs.KindSpec) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": spec.id,
        "label_key": spec.label_key,
        "allow_private": spec.allow_private,
        "sms_like": spec.sms_like,
        "details_allowed": spec.details_allowed,
        "virtual": spec.virtual,
        "public_fields": [_field_view(f) for f in spec.public_fields],
        "secret_fields": [_field_view(f) for f in spec.secret_fields],
    }
    if spec.label:
        out["label"] = spec.label
    if spec.plugin_id:
        out["plugin_id"] = spec.plugin_id
    return out


@router.get("/types")
async def get_notification_types() -> Dict[str, Any]:
    """The ordered type registry and the destination kinds.

    Output: ``{"families": [...], "types": [...], "kinds": [...], "aliases": {...}}``; every list is in display order and
    ``aliases`` maps a retired type id to the row that absorbed it (a client canonicalises a toast's type through it).
    Example: GET /api/v1/notifications/types -> 200 with 37 ``types`` rows in 8 ``families`` (the groups).
    """
    families: List[Dict[str, str]] = [{"id": f, "label_key": f"notify.family.{f}"} for f in types.FAMILIES]
    return {
        "families": families,
        "types": [_type_view(t) for t in types.ordered_types()],
        "kinds": [_kind_view(k) for k in kind_specs.ordered_kinds()],
        "aliases": dict(types.ALIASES),
    }


def _remote_origin(request: Request) -> Optional[str]:
    manager = getattr(request.app.state, "phone_link", None)
    if manager is None or not getattr(manager, "available", False):
        return None
    pairing = getattr(manager, "pairing", None)
    if pairing is not None and not getattr(pairing, "enabled", False):
        return None
    host = manager.public_host() if callable(getattr(manager, "public_host", None)) else getattr(manager, "hostname", None)
    if not isinstance(host, str) or not host.strip():
        return None
    cleaned = host.strip().lower()
    if any(ch in cleaned for ch in ("/", " ", "@", ":", "?", "#")):
        return None
    return f"https://{cleaned}"


@router.get("/cards/{toast_id}")
async def get_notification_card(toast_id: str, request: Request) -> Dict[str, Any]:
    """The card of one recorded toast, built for the owner's own screens (the web card and this computer's corner card; details on, no capability).

    Output: ``{"kind", "type", "title", "body", "sub", "lv", "snd", "acts": [[id, label]], "card": {...full card...}, "media"?}``, the same shapes
    the sealed phone payload carries (``docs/notify-cards.md``); ``test_target`` ("app" or "desktop") only on a test toast; ``media`` is the attachment descriptor (``id``, ``mime``, ``bytes``, ``w``, ``h``,
    ``dur``) the two media routes below serve, present only on a file, image or video card.
    Raises: HTTPException 404 - no toast with this id, or one that sends no notification.
    Example: GET /api/v1/notifications/cards/3f2a... -> 200 with ``kind`` "permission"
    """
    manager = request.app.state.session_manager
    event = toast_source.event_for_toast_id(manager, toast_id)
    if event is None:
        raise HTTPException(status_code=404, detail="no such notification")
    event = dataclasses.replace(event, computer=platform.node().split(".")[0][:64])
    built = await build_card(event, detail=True)
    style = effective_style(event.type_id)
    out: Dict[str, Any] = {"kind": built.kind, "type": built.type_id, "title": built.title, "body": built.body, "sub": built.sub,
                           "lv": style.level, "snd": style.sound, "acts": [list(a) for a in built.acts], "card": built.full}
    remote_origin = _remote_origin(request)
    if remote_origin:
        out["remote_origin"] = remote_origin
    test_target = toast_source.test_target_for_toast_id(manager, toast_id)
    if test_target:
        out["test_target"] = test_target
    if built.media:
        media_out = dict(built.media)
        hint_media = event.card_hint.get("media") if isinstance(event.card_hint, dict) else None
        if isinstance(hint_media, dict):
            if isinstance(hint_media.get("name"), str) and hint_media["name"].strip():
                media_out.setdefault("name", hint_media["name"].strip()[:160])
            if isinstance(hint_media.get("source_path"), str) and os.path.isabs(hint_media["source_path"]):
                media_out["source_path"] = hint_media["source_path"]
        out["media"] = media_out
    if built.item:
        out["item"] = built.item
    return out


def _serve_media(media_id: str, poster: bool) -> FileResponse:
    found = media_store.entry(media_id)
    path = (found.poster if poster else found.path) if found is not None else None
    if found is None or path is None:
        raise HTTPException(status_code=404, detail="no such media")
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    return FileResponse(path, media_type="image/png" if poster else found.mime, headers=headers, filename=media_id, content_disposition_type="attachment")


@router.get("/media/{media_id}")
async def get_notification_media(media_id: str) -> FileResponse:
    """The attachment bytes of a card (image, video or file) for the owner's own screens, with its stored mime. 404 for an unknown id."""
    return _serve_media(media_id, poster=False)


@router.get("/media/{media_id}/poster")
async def get_notification_media_poster(media_id: str) -> FileResponse:
    """The attachment's poster PNG (a video frame or a PDF first page) for the owner's own screens. 404 for an unknown id or one with no poster."""
    return _serve_media(media_id, poster=True)


def _is_streamable_mime(mime: str) -> bool:
    low = (mime or "").lower()
    return low.startswith("video/") or (low.startswith("image/") and low != "image/svg+xml")


@router.post("/media/{media_id}/ticket")
async def post_notification_media_ticket(media_id: str, request: Request) -> Dict[str, Any]:
    """Mint a short-lived signed streaming URL for one stored image or video attachment (#3540).

    Used by the floating MediaLightbox and Mac Corner Card so iOS WKWebView (`AVPlayer`) and desktop players can
    stream videos immediately over HTTP byte ranges (`206 Partial Content`) instead of buffering a whole 30+ MB blob.
    """
    found = media_store.entry(media_id)
    if found is None or not _is_streamable_mime(found.mime):
        raise HTTPException(status_code=404, detail="no such media")
    ticket = signed_links.mint(STREAM_TICKET_LABEL, [found.media_id, "media"], STREAM_TICKET_TTL_S)
    poster_url = None
    if found.poster is not None:
        poster_ticket = signed_links.mint(STREAM_TICKET_LABEL, [found.media_id, "poster"], STREAM_TICKET_TTL_S)
        poster_url = f"/api/v1/notifications/media/stream/{poster_ticket}"
    out: Dict[str, Any] = {
        "url": f"/api/v1/notifications/media/stream/{ticket}",
        "poster_url": poster_url,
        "kind": "video" if found.mime.lower().startswith("video/") else "image",
        "mime": found.mime,
        "bytes": found.size,
        "expires_in": STREAM_TICKET_TTL_S,
    }
    remote_origin = _remote_origin(request)
    if remote_origin:
        out["remote_origin"] = remote_origin
    return out


def _stream_miss(request: Request) -> JSONResponse:
    addr = request.client.host if request.client else "unknown"
    if LIMITER.blocked(addr):
        return JSONResponse({"error": "too_many_misses"}, status_code=429, headers={"Cache-Control": "no-store"})
    LIMITER.miss(addr)
    return JSONResponse({"error": "not_found"}, status_code=404, headers={"Cache-Control": "no-store"})


class DownloadTicketBody(BaseModel):
    """Optional original filename to attach to the streamed download's Content-Disposition header."""

    filename: Optional[str] = Field(default=None, max_length=200)


def _safe_download_name(raw: Optional[str], media_id: str, mime: str) -> str:
    base = os.path.basename((raw or "").replace("\\", "/")).strip()
    base = _SAFE_NAME_RX.sub("_", base).strip(". ")
    if base:
        return base[:160]
    ext = {
        "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif",
        "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm",
        "application/pdf": ".pdf", "text/html": ".html", "text/plain": ".txt", "text/markdown": ".md",
        "application/json": ".json",
    }.get((mime or "").lower().split(";")[0].strip(), "")
    return f"carnivore-{media_id[:12]}{ext}"


def _encode_ticket_name(safe_name: str) -> str:
    return base64.urlsafe_b64encode(safe_name.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_ticket_name(encoded: str) -> str:
    try:
        pad = "=" * (-len(encoded) % 4)
        return base64.urlsafe_b64decode((encoded + pad).encode("ascii")).decode("utf-8", errors="replace")
    except (ValueError, UnicodeDecodeError):
        return ""


@router.post("/media/{media_id}/download-ticket")
async def post_notification_media_download_ticket(
    media_id: str,
    body: Optional[DownloadTicketBody] = None,
) -> Dict[str, Any]:
    """Mint a short-lived signed direct-download URL for any stored attachment (image, video, PDF, HTML, file).

    Streams bytes directly from Carnivore as an HTTP attachment (`Content-Disposition: attachment`) so remote
    mobile browsers and desktop clients can save files locally without S3 links or buffering into JS memory.
    """
    found = media_store.entry(media_id)
    if found is None or found.path is None:
        raise HTTPException(status_code=404, detail="no such media")
    safe_name = _safe_download_name(body.filename if body else None, found.media_id, found.mime)
    ticket = signed_links.mint(DOWNLOAD_TICKET_LABEL, [found.media_id, _encode_ticket_name(safe_name)], DOWNLOAD_TICKET_TTL_S)
    return {
        "url": f"/api/v1/notifications/media/download/{ticket}",
        "filename": safe_name,
        "mime": found.mime,
        "bytes": found.size,
        "expires_in": DOWNLOAD_TICKET_TTL_S,
    }


@stream_router.api_route("/media/download/{ticket}", methods=["GET", "HEAD"])
async def download_notification_media(ticket: str, request: Request) -> Response:
    """Stream any stored attachment directly as a browser download by signed ticket (no S3, no JS blob buffering)."""
    try:
        fields = signed_links.verify(DOWNLOAD_TICKET_LABEL, ticket, 2)
    except signed_links.SigningUnavailable:
        fields = None
    if fields is None:
        return _stream_miss(request)
    media_id, encoded_name = fields
    found = media_store.entry(media_id)
    if found is None or found.path is None:
        return _stream_miss(request)
    safe_name = _safe_download_name(_decode_ticket_name(encoded_name), found.media_id, found.mime)
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    return FileResponse(found.path, media_type=found.mime, headers=headers,
                        filename=safe_name, content_disposition_type="attachment")


@stream_router.api_route("/media/stream/{ticket}", methods=["GET", "HEAD"])
async def stream_notification_media(ticket: str, request: Request) -> Response:
    """Stream one image or video attachment inline by signed ticket, supporting HTTP `Range` (`206 Partial Content`) and `HEAD` (#3540)."""
    try:
        fields = signed_links.verify(STREAM_TICKET_LABEL, ticket, 2)
    except signed_links.SigningUnavailable:
        fields = None
    if fields is None:
        return _stream_miss(request)
    media_id, variant = fields
    if variant not in ("media", "poster"):
        return _stream_miss(request)
    found = media_store.entry(media_id)
    if found is None or not _is_streamable_mime(found.mime):
        return _stream_miss(request)
    path = found.poster if variant == "poster" else found.path
    if path is None:
        return _stream_miss(request)
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    return FileResponse(path, media_type="image/png" if variant == "poster" else found.mime, headers=headers,
                        filename=media_id, content_disposition_type="inline")
