
from __future__ import annotations

import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest

from src.plugins.save.offload import constants as C
from src.plugins.save.offload.eligibility import Evaluator
from src.plugins.save.vault import follow, health, points, restore, units
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.identity import Identity
from src.plugins.save.vault.manifest import HOME_AGY
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.save.agy_helpers import AGY_ID, LOGS, agy, captured, rows_in, sha, tree  # noqa: F401


def _close(agy) -> None:
    agy.close()
    agy.live.clear()


def _engine(agy, rows=lambda: [], clock=time.time):
    return follow.Engine(lambda: agy.world.vault, agy.world.state, lambda: agy.sources, rows=rows, throttle=Throttle(sleep=lambda s: None), clock=clock)


def test_backing_up_a_closed_database_leaves_nothing_beside_it_in_agys_folder(agy, tmp_path):
    _t, db = agy.conversation(rows=4)
    _close(agy)
    assert sorted(os.listdir(db.parent)) == [db.name]
    vault = agy.world.vault
    assert vault.capture(agy.plan(), Identity(), "follow").status == "written"
    assert sorted(os.listdir(db.parent)) == [db.name]
    assert vault.capture(agy.plan(), Identity(), "follow").status == "unchanged"
    assert sorted(os.listdir(db.parent)) == [db.name]
    manifest = vault.manifests.newest(AGY_ID)
    shutil.rmtree(agy.home / "brain" / AGY_ID)
    done = points.restore_point(vault, AGY_ID, manifest.point_id, {HOME_AGY: agy.home})
    assert done.status == "written" and done.database == "already_present"
    assert sorted(os.listdir(db.parent)) == [db.name]


def test_a_running_agys_side_files_are_never_removed_and_none_are_added(agy):
    _t, db = agy.conversation(rows=4)
    before = sorted(os.listdir(db.parent))
    assert any(name.endswith("-wal") for name in before)
    agy.world.vault.capture(agy.plan(), Identity(), "follow")
    assert sorted(os.listdir(db.parent)) == before


def test_restore_tolerates_what_a_read_only_open_leaves_and_still_refuses_a_real_log(agy, tmp_path):
    manifest, _db = captured(agy)
    target = tmp_path / "restored"
    (target / "conversations").mkdir(parents=True)
    (target / "conversations" / f"{AGY_ID}.db-wal").write_bytes(b"")
    (target / "conversations" / f"{AGY_ID}.db-shm").write_bytes(b"\0" * 32768)
    done = points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert done.status == "written" and done.database == "restored" and rows_in(target / "conversations" / f"{AGY_ID}.db") == 3
    other = tmp_path / "other"
    (other / "conversations").mkdir(parents=True)
    (other / "conversations" / f"{AGY_ID}.db-wal").write_bytes(b"a log with frames")
    with pytest.raises(restore.RestoreConflict):
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: other})
    assert tree(other) == [f"conversations", f"conversations/{AGY_ID}.db-wal"]


def test_a_first_point_without_its_database_is_uncovered_queued_and_says_so(agy, tmp_path):
    _t, db = agy.conversation()
    _close(agy)
    good = db.read_bytes()
    db.write_bytes(b"not a sqlite database" * 100)
    clock = [time.time()]
    engine = _engine(agy, clock=lambda: clock[0])
    result = engine.run_slice()
    record = health.read(agy.world.state)
    assert result.failed == 1 and record["uncovered"] == 1 and record["pending"] == 1
    point = points.list_points(agy.world.vault, AGY_ID)[0]
    assert point["database_missing"] is True
    answer = points.restore_point(agy.world.vault, AGY_ID, point["id"], {HOME_AGY: tmp_path / "t"})
    assert answer.database == "missing" and not (tmp_path / "t" / "conversations").exists()
    db.write_bytes(good)
    for _ in range(40):
        clock[0] += 600
        engine.run_slice()
    record = health.read(agy.world.state)
    assert record["uncovered"] == 0 and any(f.role == K.ROLE_AGY_DB for f in agy.world.vault.manifests.newest(AGY_ID).files)
    assert points.list_points(agy.world.vault, AGY_ID)[0]["database_missing"] is False


def test_a_database_only_change_is_followed_without_waiting_for_the_sweep(agy):
    transcript, db = agy.conversation(rows=2)

    def rows():
        st = transcript.stat()
        return [{"path": str(transcript), "family": "agy", "kind": "conversation", "conversation_id": AGY_ID, "size": st.st_size,
                 "mtime_ns": st.st_mtime_ns, "status": "present", "dataless": 0, "gone_at": None}]

    engine = _engine(agy, rows=rows)
    assert engine.run_slice().captured == 1
    assert engine.run_slice().captured == 0
    time.sleep(0.05)
    agy.add_rows(AGY_ID, 9)
    assert engine.run_slice().captured == 1
    assert follow.needs_capture(agy.plan(), agy.world.vault.manifests.newest(AGY_ID)) is False


def test_restore_brings_back_the_lost_brain_folder_and_keeps_an_intact_database(agy, tmp_path):
    manifest, db = captured(agy, rows=5)
    _close(agy)
    shutil.rmtree(agy.home / "brain" / AGY_ID)
    before = sha(db)
    done = points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: agy.home})
    assert done.status == "written" and done.database == "already_present" and (agy.home / "brain" / AGY_ID).is_dir()
    assert sha(db) == before and sorted(os.listdir(db.parent)) == [db.name]
    again = points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: agy.home})
    assert again.status == "already_present" and again.database == "already_present"


def test_a_different_valid_database_is_kept_never_overwritten_and_the_rest_is_restored(agy):
    manifest, db = captured(agy, rows=3)
    agy.add_rows(AGY_ID, 20)
    _close(agy)
    shutil.rmtree(agy.home / "brain" / AGY_ID)
    before = sha(db)
    done = points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: agy.home})
    assert done.database == "kept_existing" and sha(db) == before and rows_in(db) == 23
    assert (agy.home / "brain" / AGY_ID / LOGS / "transcript.jsonl").is_file()


def test_an_unreadable_database_in_the_way_is_a_conflict_and_nothing_is_written(agy):
    manifest, db = captured(agy)
    _close(agy)
    shutil.rmtree(agy.home / "brain" / AGY_ID)
    db.write_bytes(b"junk" * 500)
    with pytest.raises(restore.RestoreConflict):
        points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: agy.home})
    assert not (agy.home / "brain" / AGY_ID).exists()


def test_a_conversation_with_a_database_but_no_transcript_is_backed_up_counted_and_restorable(agy, tmp_path):
    from src.core.agy import transcripts

    _t, db = agy.conversation(rows=6)
    _close(agy)
    shutil.rmtree(agy.home / "brain")
    assert [c["id"] for c in transcripts.iter_conversations(agy.home)] == []
    assert transcripts.stored_ids(agy.home) == [AGY_ID]
    assert list(units.scan_all(agy.sources)) == [AGY_ID]
    engine = _engine(agy)
    assert engine.run_slice().captured == 1
    record = health.read(agy.world.state)
    assert record["on_disk"] == 1 and record["uncovered"] == 0
    point = agy.world.vault.manifests.newest(AGY_ID)
    assert point.main() is None and [f.role for f in point.files] == [K.ROLE_AGY_DB]
    target = tmp_path / "t"
    done = points.restore_point(agy.world.vault, AGY_ID, point.point_id, {HOME_AGY: target})
    assert done.database == "restored" and done.transcript_path == target / "conversations" / f"{AGY_ID}.db" and rows_in(done.transcript_path) == 6


def test_an_agy_session_shows_what_the_backup_holds_and_an_open_database_blocks_it(agy):
    agy.conversation()
    agy.world.vault.capture(agy.plan(), Identity(), "kill")
    old = time.time() - 3 * 86400
    for path in agy.home.rglob("*"):
        if path.is_file():
            os.utime(path, (old, old))
    snapshot = ChainSnapshot(sessions=(SessionFacts("S1", "agy work", 1, "local", "stopped", "closed_by_user", False, False, AGY_ID, old),),
                             conversation_parents={}, session_parents={})
    ev = Evaluator(snapshot, RunningScan(frozenset(), 0), units.Scanner(agy.sources), agy.world.vault, time.time())
    verdict = ev.session("S1")
    (conv,) = verdict.conversations
    assert conv.on_disk and conv.bytes > 0 and conv.files == 5 and conv.point_id is not None
    assert C.REASON_NOTHING_ON_DISK not in verdict.reasons and C.REASON_VAULT_BEHIND not in conv.reasons and C.REASON_NO_VAULT_POINT not in conv.reasons
    assert C.REASON_DB_OPEN in conv.reasons and not conv.eligible and not verdict.offloadable


def test_the_copy_of_a_closed_database_equals_the_copy_of_the_same_database_open(agy):
    _t, db = agy.conversation(rows=5)
    _close(agy)
    vault = agy.world.vault
    assert vault.capture(agy.plan(), Identity(), "follow").status == "written"
    reader = sqlite3.connect(db)
    reader.execute("select count(*) from steps").fetchone()
    try:
        assert any(n.endswith("-shm") for n in os.listdir(db.parent))
        assert vault.capture(agy.plan(), Identity(), "follow").status == "unchanged"
    finally:
        reader.close()
