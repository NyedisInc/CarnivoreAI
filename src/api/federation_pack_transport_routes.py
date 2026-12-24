
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.api import pack_copy_sync, projects_service
from src.api.peer_auth import Principal, require_peer
from src.config import settings
from src.core.db import transaction
from src.core.pack.identity import home, replicas
from src.core.pack.jobs import host_admit
from src.core.pack.machines import capabilities as pack_capabilities
from src.core.pack.migrate import code
from src.core.pack.transport import blobs, bundles, inbox_sweep

logger = structlog.get_logger()
router = APIRouter(prefix="/federation/pack", tags=["federation"])
_require_replica = require_peer("replica", also=("migrate",))
pack_capabilities.register("pack.transport")


def inbox(member: bool = False) -> blobs.Inbox:
    directory = Path(settings.get_state_dir()) / "pack" / "inbox"
    if member:
        return blobs.Inbox(directory, max_peer_bytes=blobs.MAX_BLOB_BYTES, max_total_bytes=blobs.MAX_TOTAL_INBOX_BYTES - blobs.MAX_BLOB_BYTES)
    return blobs.Inbox(directory)


def _peer_only(principal: Principal) -> str:
    if not principal.is_peer or principal.grant is None:
        raise HTTPException(403, {"code": "peer_token_required", "detail": "only a paired computer sends a blob"})
    return principal.grant.peer_install_id


def is_member(principal: Principal) -> bool:
    from src.core.federation.mesh_grants import MeshGrant

    return isinstance(principal.grant, MeshGrant)


def _refuse(exc: blobs.BlobError) -> JSONResponse:
    return JSONResponse(exc.body(), status_code=exc.status)


class SealBody(BaseModel):
    """The whole-blob check sent after the last chunk."""

    model_config = ConfigDict(extra="forbid")

    size: int = Field(ge=0, le=blobs.MAX_BLOB_BYTES)
    sha256: str = Field(min_length=64, max_length=64)
    kind: str = Field(max_length=32)


class ApplyBody(BaseModel):
    """A sealed bundle blob and the project (by uid) it belongs to."""

    model_config = ConfigDict(extra="forbid")

    blob_id: str = Field(max_length=64)
    project_uid: str = Field(min_length=8, max_length=64)
    branch: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,100}$")
    remote: Optional[str] = Field(default=None, max_length=500)


def _note(blob_id: str, peer: str, kind: Any, size: int, state: str, **extra: Any) -> None:
    with closing(projects_service.open_db_or_503(settings)) as conn:
        with transaction(conn):
            blobs.ledger_note(conn, blob_id, peer, "in", kind, size, state, **extra)


def _receive(box: blobs.Inbox, blob_id: str, offset: int, data: bytes, sha256: str, peer: str, member: bool) -> int:
    if offset == 0 and data:
        try:
            inbox_sweep.sweep(box, peer, lambda: projects_service.open_db_or_503(settings))
        except (HTTPException, sqlite3.Error, OSError) as exc:
            logger.warning("pack_inbox_sweep_skipped", error=type(exc).__name__)
    return box.put(blob_id, offset, data, sha256, peer, strict_owner=member)


async def _read_chunk(request: Request, limit: int = blobs.CHUNK_BYTES) -> bytes:
    declared = (request.headers.get("content-length") or "").strip()
    if declared.isascii() and declared.isdigit() and int(declared) > limit:
        raise blobs.BlobError("chunk_too_large", 413)
    buf = bytearray()
    async for piece in request.stream():
        if len(buf) + len(piece) > limit:
            raise blobs.BlobError("chunk_too_large", 413)
        buf.extend(piece)
    return bytes(buf)


@router.put("/blobs/{blob_id}")
async def put_chunk(blob_id: str, request: Request, offset: int = Query(ge=0), principal: Principal = Depends(_require_replica)) -> Any:
    """Append one chunk at exactly the current size (the sender resumes from ``received`` on a 409). Output: {received}."""
    peer = _peer_only(principal)
    member = is_member(principal)
    try:
        data = await _read_chunk(request)
        size = await run_in_threadpool(_receive, inbox(member), blob_id, offset, data, request.headers.get("x-chunk-sha256", ""), peer, member)
        if offset == 0:
            await run_in_threadpool(_note, blob_id, peer, None, size, "receiving")
    except blobs.BlobError as exc:
        return _refuse(exc)
    return {"received": size}


@router.post("/blobs/{blob_id}/seal")
async def seal_blob(blob_id: str, body: SealBody, principal: Principal = Depends(_require_replica)) -> Any:
    """Verify the whole blob (size and sha256) and make it readable. Output: {sealed: true, size}."""
    peer = _peer_only(principal)
    member = is_member(principal)
    try:
        path = await run_in_threadpool(lambda: inbox(member).seal(blob_id, body.size, body.sha256, body.kind, peer=peer, strict_owner=member))
    except blobs.BlobError as exc:
        return _refuse(exc)
    await run_in_threadpool(lambda: _note(blob_id, peer, body.kind, body.size, "sealed", sha256=body.sha256, path=str(path)))
    return {"sealed": True, "size": body.size}


@router.get("/blobs/{blob_id}")
async def blob_status(blob_id: str, principal: Principal = Depends(_require_replica)) -> Any:
    """How much of a blob is here and whether it is sealed (resume after a link loss). Output: {received, sealed}."""
    peer = _peer_only(principal)
    member = is_member(principal)
    try:
        return await run_in_threadpool(lambda: inbox(member).status(blob_id, peer=peer, strict_owner=member))
    except blobs.BlobError as exc:
        return _refuse(exc)


@router.post("/bundle/apply")
async def apply_bundle(body: ApplyBody, request: Request, principal: Principal = Depends(_require_replica)) -> Any:
    """Fetch a sealed bundle into ``refs/carnivore/<sender>/...`` of the project's checkout here, then delete the blob.

    Inputs: body (ApplyBody). Output: {refs} (how many refs the sender's namespace holds now).
    Raises: HTTPException 403 not a peer or ``not_a_counterpart``, 404 ``unknown_project`` / ``unknown_blob``, 409
      ``project_moved_away`` / ``bundle_unverified`` / ``bundle_apply_failed``.
    """
    sender = _peer_only(principal)
    member = is_member(principal)
    applied: Dict[str, Any] = {}

    def run() -> Dict[str, Any]:
        with closing(projects_service.open_db_or_503(settings)) as conn:
            row = conn.execute("SELECT * FROM projects WHERE uid = ?", (body.project_uid,)).fetchone()
            if row is None:
                raise HTTPException(404, {"code": "unknown_project", "detail": "no project with that uid here"})
            project = dict(row)
            applied.update(project)
            if project["pack_state"] == home.MOVED_AWAY:
                raise home.ProjectMovedAway(project["display_name"], home.machine_label(conn, project.get("moved_to_install_id")), project["root"])
            counterparts = {r["install_id"] for r in replicas.list_replicas(conn, project["uid"])} if project["pack_state"] == home.HOME \
                else {project.get("home_install_id")}
            if sender not in counterparts:
                raise HTTPException(403, {"code": "not_a_counterpart", "detail": "that computer is neither this project's home nor its replica"})
            if member:
                company = conn.execute("SELECT c.uid FROM projects p JOIN companies c ON c.id = p.company_id WHERE p.uid = ?", (project["uid"],)).fetchone()
                host_admit.enforce_member_hosting(project["uid"], company[0] if company else None)
                if project["pack_state"] == home.REPLICA and bundles.inside_other_repo(project["root"], air_gap=bool(project.get("air_gap"))):
                    raise HTTPException(403, {"code": "member_root_refused", "detail": "this copy's folder is not its own git repository"})
        try:
            path = inbox().sealed_path(body.blob_id, peer=sender)
        except blobs.BlobError as exc:
            raise HTTPException(exc.status, {"code": exc.code}) from exc
        try:
            refs = bundles.apply_bundle(project["root"], str(path), sender, air_gap=bool(project.get("air_gap")))
        except bundles.BundleError as exc:
            raise HTTPException(409, {"code": exc.code, "detail": exc.detail}) from exc
        inbox().remove(body.blob_id)
        if project["pack_state"] == home.REPLICA and body.branch:
            try:
                code.checkout_replica(project["root"], sender, body.branch, body.remote, air_gap=bool(project.get("air_gap")))
            except code.CodeError as exc:
                raise HTTPException(409, {"code": exc.code, "detail": exc.detail}) from exc
        return {"refs": refs}

    logger.info("pack_bundle_apply", project_uid=body.project_uid, sender=sender)
    answer = await run_in_threadpool(run)
    await pack_copy_sync.after_apply(request.app.state, applied, sender)
    return answer
