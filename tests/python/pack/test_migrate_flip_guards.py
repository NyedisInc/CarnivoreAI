
from __future__ import annotations

import asyncio
import hashlib
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from src.api import federation_pack_transport_routes as transport_routes
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.pack.identity import home
from src.core.pack.machines import restrictions as restrict
from src.core.pack.migrate import ops, receive
from src.core.pack.transport import blobs


def _setup_target(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    db_file = db_path_for(state)
    proj_dir = tmp_path / "projects" / "demo"
    proj_dir.mkdir(parents=True)
    with closing(connect(db_file)) as conn:
        conn.execute(
            "INSERT INTO projects (display_name, root, raw_path, source, created_at, updated_at, uid, pack_state, home_install_id) "
            "VALUES ('demo', ?, ?, 'user', '2026-10-01T00:00:00Z', '2026-10-01T00:00:00Z', 'uid-demo-1', ?, 'src-peer-1')",
            (str(proj_dir), str(proj_dir), home.REPLICA),
        )
        ops.create(
            conn,
            op_id="op-1",
            kind="project",
            role="target",
            subject_uid="uid-demo-1",
            source_install_id="src-peer-1",
            target_install_id="dst-peer-1",
            state="verifying",
            step="verify",
            detail={"root": str(proj_dir), "rung": "git"},
        )
        conn.commit()
    env = receive.TargetEnv(
        open_db=lambda: connect(db_file),
        state_dir=str(state),
        inbox=blobs.Inbox(state / "inbox"),
        install_id="dst-peer-1",
        restrictions=lambda: restrict.Restrictions(),
        projects_dir=str(tmp_path / "projects"),
    )
    return env, db_file


def test_h6_flip_refuses_unverified_step_and_wrong_sender(tmp_path: Path) -> None:
    env, db_file = _setup_target(tmp_path)

    with pytest.raises(receive.MigrateRefused) as wrong_peer:
        receive.flip(env, "attacker-peer-2", {"op_id": "op-1"})
    assert wrong_peer.value.status == 403 and wrong_peer.value.code == "wrong_sender"

    with pytest.raises(receive.MigrateRefused) as unverified:
        receive.flip(env, "src-peer-1", {"op_id": "op-1"})
    assert unverified.value.status == 409 and unverified.value.code == "not_verified"

    with closing(connect(db_file)) as conn:
        ops.update(conn, "op-1", "target", step="flip")
        conn.commit()
    with pytest.raises(receive.MigrateRefused) as wrong_peer_after:
        receive.flip(env, "attacker-peer-2", {"op_id": "op-1"})
    assert wrong_peer_after.value.status == 403

    res = receive.flip(env, "src-peer-1", {"op_id": "op-1"})
    assert res["flipped"] is True

    with pytest.raises(receive.MigrateRefused) as probe:
        receive.flip(env, "attacker-peer-2", {"op_id": "op-1"})
    assert probe.value.status == 403


def test_low_pack_blob_put_chunk_rejects_oversize_before_buffering() -> None:
    read_calls = 0

    async def recv_should_not_run():
        nonlocal read_calls
        read_calls += 1
        return {"type": "http.request", "body": b"x" * 1024, "more_body": False}

    req_cl = Request(
        {
            "type": "http",
            "method": "PUT",
            "path": "/api/v1/federation/pack/blobs/b-12345678",
            "query_string": b"offset=0",
            "headers": [(b"content-length", str(blobs.CHUNK_BYTES + 1).encode())],
        },
        receive=recv_should_not_run,
    )
    with pytest.raises(blobs.BlobError) as exc_cl:
        asyncio.run(transport_routes._read_chunk(req_cl))
    assert (exc_cl.value.status, exc_cl.value.code) == (413, "chunk_too_large")
    assert read_calls == 0

    chunks = [b"a" * 600, b"b" * 600, b"c" * 600]
    streamed = 0

    async def recv_stream():
        nonlocal streamed
        streamed += 1
        piece = chunks.pop(0)
        return {"type": "http.request", "body": piece, "more_body": bool(chunks)}

    req_stream = Request(
        {
            "type": "http",
            "method": "PUT",
            "path": "/api/v1/federation/pack/blobs/b-12345678",
            "query_string": b"offset=0",
            "headers": [],
        },
        receive=recv_stream,
    )
    with pytest.raises(blobs.BlobError) as exc_stream:
        asyncio.run(transport_routes._read_chunk(req_stream, limit=1000))
    assert (exc_stream.value.status, exc_stream.value.code) == (413, "chunk_too_large")
    assert streamed == 2
