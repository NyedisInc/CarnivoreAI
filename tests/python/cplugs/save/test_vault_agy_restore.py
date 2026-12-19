from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import replace
from pathlib import Path
from typing import List, Tuple

import pytest

from src.plugins.save import capture_hook
from src.plugins.save.vault import agy_digest, agy_ingest, agy_restore, follow, health, points, restore, units
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.identity import Identity
from src.plugins.save.vault.manifest import HOME_AGY, FileEntry, Manifest
from src.plugins.save.vault.units import Sources
from src.plugins.sdk import save_triggers, vault_agy
from src.plugins.sdk.blob_codec import Throttle
from tests.python.cplugs.save.agy_helpers import (AGY_ID, LOGS, OTHER_ID, PROMPT, Agy, agy, captured as _captured, rows_in, rows_in_main_file_only,  # noqa: F401
                                                  sha, transcript_lines, tree as _tree)
from tests.python.cplugs.save.vault_helpers import CONV, World, jsonl



def _captured(agy, rows: int = 3) -> Tuple[Manifest, Path]:
    _t, db = agy.conversation(rows=rows)
    agy.world.vault.capture(agy.plan(), Identity(), "kill")
    return agy.world.vault.manifests.newest(AGY_ID), db


def _tree(home: Path) -> List[str]:
    return sorted(str(p.relative_to(home)) for p in home.rglob("*")) if home.exists() else []


def test_delete_then_restore_puts_back_every_byte_and_a_resumable_database(agy, tmp_path):
    manifest, _db = _captured(agy, rows=5)
    originals = {p.relative_to(agy.home).as_posix(): sha(p) for p in (agy.home / "brain").rglob("*") if p.is_file()}
    target = tmp_path / "restored"
    done = points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert done.status == "written" and done.transcript_path == target / "brain" / AGY_ID / LOGS / "transcript.jsonl"
    assert done.subagents_written == len(manifest.files) - 1
    restored = {p.relative_to(target).as_posix(): sha(p) for p in (target / "brain").rglob("*") if p.is_file()}
    assert restored == originals
    assert rows_in(target / "conversations" / f"{AGY_ID}.db") == 5
    assert oct(os.stat(target / "conversations" / f"{AGY_ID}.db").st_mode & 0o777) == "0o600"
    assert not (target / "settings.json").exists() and not list(target.rglob("*-wal")) and not list(target.rglob("*-shm"))
    again = points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert again.status == "already_present" and again.subagents_written == 0


def test_restore_refuses_to_overwrite_a_different_file_and_writes_nothing(agy, tmp_path):
    manifest, _db = _captured(agy)
    target = tmp_path / "restored"
    clash = target / "brain" / AGY_ID / "scratch" / "notes.md"
    clash.parent.mkdir(parents=True)
    clash.write_text("someone else's note")
    before = _tree(target)
    with pytest.raises(restore.RestoreConflict) as raised:
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert raised.value.paths == [clash]
    assert clash.read_text() == "someone else's note" and _tree(target) == before


def test_restore_refuses_a_stale_wal_beside_a_missing_database(agy, tmp_path):
    manifest, _db = _captured(agy)
    target = tmp_path / "restored"
    (target / "conversations").mkdir(parents=True)
    (target / "conversations" / f"{AGY_ID}.db-wal").write_bytes(b"stale log")
    with pytest.raises(restore.RestoreConflict):
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert not (target / "brain").exists() and not (target / "conversations" / f"{AGY_ID}.db").exists()


def test_restore_refuses_a_linked_destination_and_a_linked_home_folder(agy, tmp_path):
    manifest, _db = _captured(agy)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = tmp_path / "restored"
    target.mkdir()
    (target / "brain").symlink_to(outside)
    with pytest.raises(restore.RestoreError):
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert list(outside.iterdir()) == []
    (target / "brain").unlink()
    link_dest = target / "brain" / AGY_ID / "scratch" / "notes.md"
    link_dest.parent.mkdir(parents=True)
    link_dest.symlink_to(outside / "x")
    with pytest.raises(restore.RestoreConflict):
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert list(outside.iterdir()) == []


def test_a_failure_in_the_middle_leaves_no_half_restored_conversation(agy, tmp_path, monkeypatch):
    manifest, _db = _captured(agy)
    target = tmp_path / "restored"
    real = restore.write_entry
    written: List[str] = []

    def failing(blobs, entry: FileEntry, dest: Path, **kw):
        if entry.role == K.ROLE_AGY_DB:
            raise restore.RestoreError("simulated disk failure")
        real(blobs, entry, dest, **kw)
        written.append(entry.rel)

    monkeypatch.setattr(restore, "write_entry", failing)
    with pytest.raises(restore.RestoreError):
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert len(written) == len(manifest.files) - 1
    assert _tree(target) == []


def test_a_damaged_chunk_is_an_error_and_leaves_nothing(agy, tmp_path):
    manifest, _db = _captured(agy)
    db_entry = next(f for f in manifest.files if f.role == K.ROLE_AGY_DB)
    blob, _codec = agy.world.vault.blobs.find(db_entry.chunks[0].sha256)
    data = bytearray(blob.read_bytes())
    data[len(data) // 2] ^= 0xFF
    blob.write_bytes(bytes(data))
    target = tmp_path / "restored"
    with pytest.raises(restore.RestoreError):
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert _tree(target) == []


@pytest.mark.parametrize("home,rel,role", [
    (HOME_AGY, "settings.json", K.ROLE_CONVERSATION_OTHER),
    (HOME_AGY, f"brain/{OTHER_ID}/x.md", K.ROLE_CONVERSATION_OTHER),
    (HOME_AGY, f"brain/{AGY_ID}/x/../../../settings.json", K.ROLE_CONVERSATION_OTHER),
    (HOME_AGY, f"conversations/{OTHER_ID}.db", K.ROLE_AGY_DB),
    (HOME_AGY, f"conversations/{AGY_ID}.db-wal", K.ROLE_CONVERSATION_OTHER),
    ("claude", f"brain/{AGY_ID}/x.md", K.ROLE_CONVERSATION_OTHER),
])
def test_a_point_naming_anything_but_this_conversations_two_paths_is_refused_whole(agy, tmp_path, home, rel, role):
    manifest, _db = _captured(agy)
    hostile = replace(manifest, files=[*manifest.files, replace(manifest.files[0], home=home, rel=rel, role=role)])
    target = tmp_path / "restored"
    with pytest.raises(restore.RestoreError):
        agy_restore.restore_agy_point(agy.world.vault.blobs, hostile, AGY_ID, target)
    assert _tree(target) == []
