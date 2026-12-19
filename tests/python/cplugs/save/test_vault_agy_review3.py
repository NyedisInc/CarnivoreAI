
from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from src.plugins.save.vault import agy_ingest, sidedb
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.identity import Identity
from tests.python.cplugs.save.agy_helpers import AGY_ID, agy  # noqa: F401
from tests.python.cplugs.save.test_vault_agy_review2 import _cap, _kept, _make, _shut


def test_two_short_tables_growing_from_one_row_to_twelve_keep_nothing(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    for n in range(1, 13):
        _make(db, n, meta=n)
        _cap(agy)
    assert _kept(agy) == []


def test_a_real_lost_generation_survives_fifteen_growth_captures(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 40, tag="old")
    _cap(agy)
    _make(db, 0, meta=0)
    _cap(agy)
    (lost,) = _kept(agy)
    for n in range(1, 16):
        _make(db, n, tag="new", meta=n)
        _cap(agy)
    assert _kept(agy) == [lost]


def test_a_true_replacement_of_short_tables_is_still_caught(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 5, tag="a", meta=5)
    _cap(agy)
    _make(db, 5, tag="b", meta=5)
    _cap(agy)
    assert len(_kept(agy)) == 1


def test_an_entry_in_the_old_digest_shape_is_read_without_a_crash(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 6)
    _cap(agy)
    entry = next(f for f in agy.world.vault.manifests.newest(AGY_ID).files if f.role == K.ROLE_AGY_DB)
    old_shape = replace(entry, digests=[{"tables": {"steps": [6, "9" * 64], "meta": [3, "8" * 64]}}])
    assert agy_ingest.rows_lost(old_shape, entry) is False
    assert agy_ingest.rows_lost(replace(entry, digests=[{"tables": "nonsense"}]), entry) is False
    assert agy_ingest.rows_lost(replace(entry, digests=["not a dict"]), entry) is False


def test_text_that_is_not_utf8_still_counts_its_rows(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 5)
    conn = sqlite3.connect(db)
    conn.execute("insert into steps values (100, CAST(x'fffe80' AS TEXT))")
    conn.commit()
    conn.close()
    assert _cap(agy).status == "written"
    entry = next(f for f in agy.world.vault.manifests.newest(AGY_ID).files if f.role == K.ROLE_AGY_DB)
    assert entry.lines == 6 + 3 and entry.digests


def test_a_really_locked_copy_ends_at_its_deadline_and_leaves_no_thread_or_file(agy, monkeypatch, tmp_path):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    _make(db, 5)
    monkeypatch.setattr(K, "AGY_COPY_SECONDS", 0.4)
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute("begin exclusive")
    holder.execute("insert into steps values (999, 'locked')")
    assert agy_ingest.side_files_exist(db)
    threads, files = threading.active_count(), len(os.listdir("/dev/fd"))
    try:
        for i in range(6):
            work = tmp_path / f"w{i}"
            work.mkdir()
            started = time.monotonic()
            with pytest.raises(sidedb.SnapshotFailed):
                agy_ingest.snapshot_db(db, work / "copy.db", work)
            assert time.monotonic() - started < 5
    finally:
        holder.execute("rollback")
        holder.close()
    assert threading.active_count() == threads and len(os.listdir("/dev/fd")) <= files


def test_the_default_snapshot_of_other_callers_has_no_deadline(tmp_path):
    db = tmp_path / "x.db"
    conn = sqlite3.connect(db)
    conn.execute("create table t (a)")
    conn.commit()
    conn.close()
    sidedb.snapshot(db, tmp_path / "copy.db")
    assert (tmp_path / "copy.db").exists()


def test_a_slow_but_unlocked_copy_outlasting_the_deadline_is_kept(tmp_path):
    db = tmp_path / "x.db"
    conn = sqlite3.connect(db)
    conn.execute("create table t (a)")
    conn.executemany("insert into t values (?)", [(os.urandom(200).hex(),) for _ in range(3000)])
    conn.commit()
    conn.close()
    sidedb.snapshot(db, tmp_path / "copy.db", deadline_seconds=1e-9)
    c = sqlite3.connect(tmp_path / "copy.db")
    assert c.execute("select count(*) from t").fetchone()[0] == 3000
    c.close()


def test_the_newest_row_of_every_table_changing_from_running_to_done_keeps_nothing(agy):
    _t, db = agy.conversation(rows=1)
    _shut(agy)
    for n in range(3, 11):
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(str(db) + suffix).unlink(missing_ok=True)
        conn = sqlite3.connect(db)
        for table in ("steps", "meta"):
            conn.execute(f"create table {table} (k integer primary key, v text)")
            conn.executemany(f"insert into {table} values (?, ?)", [(i, f"{table}{i}-done") for i in range(n - 1)] + [(n - 1, f"{table}{n - 1}-running")])
        conn.commit()
        conn.close()
        _cap(agy)
    assert _kept(agy) == []
