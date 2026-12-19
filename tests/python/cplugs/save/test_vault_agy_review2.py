
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import List

from src.plugins.save.vault import agy_ingest, follow, health, sidedb
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.identity import Identity
from src.plugins.sdk.blob_codec import Throttle
from tests.python.cplugs.save.agy_helpers import Agy, AGY_ID, agy  # noqa: F401
from tests.python.cplugs.save.vault_helpers import CONV, World, jsonl


def _make(db: Path, steps: int, tag: str = "x", meta: int = 3) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(db) + suffix).unlink(missing_ok=True)
    conn = sqlite3.connect(db)
    conn.execute("create table steps (n integer primary key, body text)")
    conn.execute("create table meta (k integer primary key, v text)")
    conn.executemany("insert into steps values (?, ?)", [(i, f"{tag}{i}") for i in range(steps)])
    conn.executemany("insert into meta values (?, ?)", [(i, f"{tag}m{i}") for i in range(meta)])
    conn.commit()
    conn.close()


def _shut(agy) -> None:
    agy.close()
    agy.live.clear()


def _kept(agy) -> List[str]:
    store = agy.world.vault.manifests
    return [p for p in store.point_ids(AGY_ID) if store.is_kept(AGY_ID, p)]


def _cap(agy):
    return agy.world.vault.capture(agy.plan(), Identity(), "follow")


def test_a_kept_point_that_cannot_be_read_for_a_moment_keeps_its_markers(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 10)
    _cap(agy)
    _make(db, 0, meta=0)
    _cap(agy)
    (first,) = _kept(agy)
    store = agy.world.vault.manifests
    path = store.unit_dir(AGY_ID) / f"{first}.json"
    good = path.read_bytes()
    _make(db, 30)
    _cap(agy)
    path.write_bytes(b"{ not json")
    _make(db, 1, meta=0)
    _cap(agy)
    path.write_bytes(good)
    assert store.is_kept(AGY_ID, first) and (store.unit_dir(AGY_ID) / f"{first}{K.DBKEPT_SUFFIX}").exists()


def test_a_database_with_a_rollback_journal_is_never_raw_copied(agy, monkeypatch):
    _t, db = agy.conversation(rows=2)
    _shut(agy)
    assert not agy_ingest.side_files_exist(db)
    Path(str(db) + "-journal").write_bytes(b"\0" * 512)
    assert agy_ingest.side_files_exist(db)
    copied: List[str] = []
    real = agy_ingest.shutil.copyfile
    monkeypatch.setattr(agy_ingest.shutil, "copyfile", lambda a, b: copied.append(str(a)) or real(a, b))
    work = agy.home.parent / "w"
    work.mkdir()
    try:
        agy_ingest.snapshot_db(db, work / "copy.db", work)
    except sidedb.SnapshotFailed:
        pass
    assert copied == []


def test_up_to_five_generations_of_lost_rows_survive_and_no_more(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    for i in range(1, 8):
        _make(db, 10 * i, tag=f"g{i}-")
        _cap(agy)
        _make(db, 0, meta=0)
        _cap(agy)
    kept = _kept(agy)
    assert len(kept) == K.AGY_KEEP_MAX
    store = agy.world.vault.manifests
    rows = sorted(next(f.lines for f in store.read(AGY_ID, p).files if f.role == K.ROLE_AGY_DB) for p in kept)
    assert rows == [30 + 3, 40 + 3, 50 + 3, 60 + 3, 70 + 3]


def test_a_database_replaced_by_another_with_as_many_rows_is_a_loss_but_normal_use_is_not(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 20, tag="a")
    _cap(agy)
    conn = sqlite3.connect(db)
    conn.execute("update meta set v = 'rewritten' where k = 0")
    conn.executemany("insert into steps values (?, 'more')", [(100 + i,) for i in range(5)])
    conn.commit()
    conn.close()
    _cap(agy)
    assert _kept(agy) == []
    _make(db, 25, tag="b")
    _cap(agy)
    assert len(_kept(agy)) == 1


def test_a_database_that_cannot_be_counted_is_still_backed_up_and_keeps_the_prior_point(agy, monkeypatch):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 12)
    _cap(agy)
    (known,) = agy.world.vault.manifests.point_ids(AGY_ID)

    def boom(path):
        raise sqlite3.OperationalError("no such module: vec0")

    monkeypatch.setattr(agy_ingest, "table_facts", boom)
    for i in range(3):
        _make(db, 12 + i, tag=f"u{i}")
        outcome = _cap(agy)
        assert outcome.status == "written" and not outcome.failures
    store = agy.world.vault.manifests
    newest = store.newest(AGY_ID)
    entry = next(f for f in newest.files if f.role == K.ROLE_AGY_DB)
    assert entry.lines == K.AGY_ROWS_UNKNOWN and entry.chunks
    assert _kept(agy) == [known]


def test_a_virtual_table_is_skipped_and_a_vault_path_with_odd_characters_still_counts(agy, tmp_path):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 7)
    conn = sqlite3.connect(db)
    conn.execute("pragma writable_schema=1")
    conn.execute("insert into sqlite_master(type, name, tbl_name, rootpage, sql) values ('table', 'vec', 'vec', 0, 'CREATE VIRTUAL TABLE vec USING vec0(e)')")
    conn.commit()
    conn.close()
    copy = tmp_path / "x"
    copy.mkdir()
    (copy / "c.db").write_bytes(db.read_bytes())
    rows, tables = agy_ingest.table_facts(copy / "c.db")
    assert rows == 7 + 3 and sorted(tables) == ["meta", "steps"]
    for name in ("a#b", "a?b", "a%20b", "a b"):
        odd = tmp_path / name
        odd.mkdir()
        (odd / "c.db").write_bytes(db.read_bytes())
        assert agy_ingest.table_facts(odd / "c.db")[0] == 10


def test_a_locked_database_costs_a_failure_not_the_followers_thread(agy, monkeypatch):
    _t, db = agy.conversation(rows=2)
    _shut(agy)
    _make(db, 5)
    world = agy.world
    world.write_conversation(jsonl(5))
    monkeypatch.setattr(K, "AGY_COPY_SECONDS", 0.4)
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute("begin exclusive")
    holder.execute("insert into steps values (999, 'locked')")
    engine = follow.Engine(lambda: world.vault, world.state, lambda: agy.sources, rows=lambda: [], throttle=Throttle(sleep=lambda s: None))
    started = time.monotonic()
    try:
        result = engine.run_slice()
    finally:
        holder.execute("rollback")
        holder.close()
    assert time.monotonic() - started < 10 and result.failed == 1 and world.vault.manifests.newest(CONV) is not None
    assert health.read(world.state)["uncovered"] == 1


def test_a_database_unreadable_since_a_good_point_raises_the_standing_alert_once(agy):
    ids = [AGY_ID, "08b90c11-a1f0-4a67-bfd0-73c99ec89157", "11111111-2222-4333-8444-555555555555"]
    dbs = []
    for i in ids:
        _t, db = agy.conversation(i, rows=2)
        dbs.append(db)
    _shut(agy)
    clock = [time.time()]
    engine = follow.Engine(lambda: agy.world.vault, agy.world.state, lambda: agy.sources, rows=lambda: [], throttle=Throttle(sleep=lambda s: None),
                           clock=lambda: clock[0])
    engine.run_slice()
    assert health.read(agy.world.state)["uncovered"] == 0
    for db in dbs:
        db.write_bytes(b"junk" * 900)
    clock[0] += 22000
    for _ in range(40):
        engine.run_slice()
        clock[0] += 600
    record = health.read(agy.world.state)
    facts = health.evaluate(record, now=clock[0])
    assert record["uncovered"] == 3 and facts["uncovered_overdue"] == 3
    for db, conv in zip(dbs, ids):
        _make(db, 2)
    for _ in range(40):
        clock[0] += 600
        engine.run_slice()
    assert health.read(agy.world.state)["uncovered"] == 0


def test_a_kept_database_answer_carries_the_rows_of_both(agy):
    from src.plugins.save.vault import points
    from src.plugins.save.vault.manifest import HOME_AGY

    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 50, meta=0)
    _cap(agy)
    point = agy.world.vault.manifests.newest(AGY_ID).point_id
    _make(db, 4, tag="other", meta=0)
    done = points.restore_point(agy.world.vault, AGY_ID, point, {HOME_AGY: agy.home})
    assert done.database == "kept_existing" and (done.database_rows, done.backup_rows) == (4, 50)
