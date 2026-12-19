
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi import HTTPException

from src.plugins.save.offload import agy_verify
from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes
from src.plugins.save.vault import agy_ingest
from tests.python.cplugs.save.agy_helpers import AGY_ID, LOGS, agy  # noqa: F401
from tests.python.cplugs.save.offload.agy_offload_helpers import closed_conversation, install, lsof, tree_of  # noqa: F401
from tests.python.cplugs.save.offload.test_agy_offload import refusal, world  # noqa: F401


def sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def held_everything(agy, db: Path) -> bool:
    return db.exists() and (agy.home / "brain" / AGY_ID / LOGS / "transcript.jsonl").is_file()



def test_a_file_added_since_the_point_makes_it_not_eligible_and_moves_nothing(world, lsof):
    agy, db, ledger = world
    extra = agy.home / "brain" / AGY_ID / "scratch" / "late.md"
    extra.write_text("written after the backup")
    os.utime(extra, (1.0, 1.0))
    before = tree_of(agy.home)
    body = refusal(agy)
    assert C.REASON_VAULT_BEHIND in body["reasons"]
    assert tree_of(agy.home) == before and ledger.get(AGY_ID) is None


def test_a_database_changed_in_place_since_the_point_is_refused_by_reading_the_backup_back(world, lsof):
    agy, db, ledger = world
    conn = sqlite3.connect(db)
    conn.execute("update steps set body = substr('zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz', 1, length(body))")
    conn.commit()
    conn.close()
    os.utime(db, (1.0, 1.0))
    before = tree_of(agy.home)
    body = refusal(agy)
    assert body["code"] == C.CODE_VERIFY_FAILED and ".db" in body["detail"]
    assert tree_of(agy.home) == before and ledger.get(AGY_ID) is None


def test_a_point_that_never_counted_the_rows_proves_nothing_and_refuses(agy, monkeypatch, tmp_path, lsof):
    def boom(path):
        raise sqlite3.OperationalError("no such module: vec0")

    with monkeypatch.context() as patch:
        patch.setattr(agy_ingest, "table_facts", boom)
        closed_conversation(agy)
    install(agy, monkeypatch, tmp_path)
    body = refusal(agy)
    assert body["code"] == C.CODE_VERIFY_FAILED and "rows" in body["detail"]


def test_rows_that_differ_from_the_points_are_refused_even_when_the_bytes_match(world, lsof, monkeypatch):
    agy, db, ledger = world
    real = agy_ingest.table_facts
    monkeypatch.setattr(agy_ingest, "table_facts", lambda p: (lambda r: (r[0] + 1, r[1]))(real(p)))
    body = refusal(agy)
    assert body["code"] == C.CODE_VERIFY_FAILED and "row counts" in body["detail"]
    assert ledger.get(AGY_ID) is None and db.exists()


def test_a_damaged_vault_chunk_refuses_the_offload(world, lsof):
    agy, db, ledger = world
    point = agy.world.vault.manifests.newest(AGY_ID)
    entry = next(f for f in point.files if f.role == "agy_db")
    blob, _codec = agy.world.vault.blobs.find(entry.chunks[0].sha256)
    data = bytearray(blob.read_bytes())
    data[len(data) // 2] ^= 0xFF
    blob.write_bytes(bytes(data))
    body = refusal(agy)
    assert body["code"] == C.CODE_VERIFY_FAILED
    assert db.exists() and ledger.get(AGY_ID) is None



def test_a_process_with_the_database_open_refuses_the_offload(world, lsof):
    agy, db, ledger = world
    lsof.open_paths.append(str(db))
    body = refusal(agy)
    assert C.REASON_AGY_LIVE in body["reasons"] and held_everything(agy, db) and ledger.get(AGY_ID) is None


def test_a_check_that_cannot_run_is_never_read_as_nobody(world, lsof):
    agy, db, ledger = world
    lsof.fail = True
    body = refusal(agy)
    assert C.REASON_AGY_UNCHECKED in body["reasons"] and held_everything(agy, db)


def test_an_open_database_a_journal_or_a_live_log_refuses_the_offload(world, lsof):
    agy, db, ledger = world
    Path(str(db) + "-journal").write_bytes(b"\0" * 512)
    assert C.REASON_DB_OPEN in refusal(agy)["reasons"]
    Path(str(db) + "-journal").unlink()
    Path(str(db) + "-wal").write_bytes(b"frames")
    assert C.REASON_DB_OPEN in refusal(agy)["reasons"]
    assert held_everything(agy, db)


def test_a_held_presence_lock_and_a_live_bridge_state_each_refuse_the_offload(world, lsof):
    agy, db, ledger = world
    lock = agy.home / "presence" / f"{AGY_ID}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("")
    fd = os.open(lock, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert C.REASON_AGY_LIVE in refusal(agy)["reasons"]
    finally:
        os.close(fd)
    bridge = agy.world.state / "agy-state"
    bridge.mkdir(parents=True, exist_ok=True)
    (bridge / f"{os.getpid()}.json").write_text(json.dumps({"conversation_id": AGY_ID, "agent_state": "idle"}))
    assert C.REASON_AGY_LIVE in refusal(agy)["reasons"]
    assert held_everything(agy, db)


def test_a_process_that_opens_the_conversation_after_the_check_stops_the_move_and_puts_everything_back(world, lsof, monkeypatch):
    agy, db, ledger = world
    real = agy_verify.verify_agy_conversation

    def verified_then_opened(*args, **kwargs):
        done = real(*args, **kwargs)
        lsof.open_paths.append(str(db))
        return done

    monkeypatch.setattr(agy_verify, "verify_agy_conversation", verified_then_opened)
    before = tree_of(agy.home)
    body = refusal(agy)
    assert body["code"] == C.CODE_IN_USE
    assert tree_of(agy.home) == before and ledger.get(AGY_ID) is None and not (agy.world.state / C.HOLDING_DIRNAME / AGY_ID).exists()



def test_the_database_and_its_side_files_move_as_one_unit_into_the_holding_folder_and_nothing_is_deleted(world, lsof):
    agy, db, ledger = world
    Path(str(db) + "-wal").write_bytes(b"")
    Path(str(db) + "-shm").write_bytes(b"\0" * 32768)
    originals = {p.name: sha_of(p) for p in db.parent.iterdir()}
    offload_routes._run("S1", False)
    assert not db.parent.exists() or list(db.parent.iterdir()) == []
    held = agy.world.state / C.HOLDING_DIRNAME / AGY_ID / "agy" / "conversations"
    assert {p.name: sha_of(p) for p in held.iterdir()} == originals


def test_a_move_that_fails_half_way_puts_every_file_back_and_leaves_no_ledger_entry(world, lsof, monkeypatch):
    agy, db, ledger = world
    Path(str(db) + "-shm").write_bytes(b"\0" * 32768)
    before = tree_of(agy.home)
    real = os.rename
    count = {"n": 0}

    def failing(src, dst, *a, **k):
        if C.HOLDING_DIRNAME in str(dst):
            count["n"] += 1
            if count["n"] == 3:
                raise OSError(28, "No space left on device")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "rename", failing)
    with pytest.raises(HTTPException) as caught:
        offload_routes._run("S1", False)
    body = caught.value.detail
    monkeypatch.setattr(os, "rename", real)
    assert body["code"] == C.CODE_MOVE_FAILED and body["stuck"] == []
    assert tree_of(agy.home) == before and ledger.get(AGY_ID) is None
