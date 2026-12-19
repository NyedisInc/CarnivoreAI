
from __future__ import annotations

import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from typing import List

from src.plugins.save.vault import gone_watch, manifest as M, points, restore, retention
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.identity import Identity
from src.plugins.save.vault.manifest import HOME_AGY
from src.plugins.save.vault.store import Vault
from tests.python.cplugs.save.agy_helpers import AGY_ID, agy, rows_in  # noqa: F401
from tests.python.cplugs.save.vault_helpers import jsonl

OLD_HOMES = ("claude", "codex", "state", "folder")


def _twelve(agy) -> List[str]:
    ids = [str(uuid.uuid4()) for _ in range(12)]
    for conv in ids:
        agy.conversation(conv, rows=1)
        agy.world.vault.capture(agy.plan(conv), Identity(), "follow")
    return ids


def _delete_all(agy) -> None:
    agy.close()
    agy.live.clear()
    shutil.rmtree(agy.home / "brain")
    shutil.rmtree(agy.home / "conversations")


def test_an_older_builds_unreadable_manifest_error_is_not_believed_after_a_restart(agy, monkeypatch):
    agy.conversation()
    world = agy.world
    world.write_conversation(jsonl(5))
    world.capture()
    vault = world.vault
    vault.capture(agy.plan(), Identity(), "follow")
    orphan, _size, _new = vault.blobs.put(b"orphan chunk" * 10)
    with monkeypatch.context() as patch:
        patch.setattr(M, "HOMES", OLD_HOMES)
        old = Vault(vault.root)
        retention.assess(old)
        assert retention.collect_garbage(old, grace=0, now=time.time() + 10)["skipped"] == 1
    new = Vault(vault.root)
    assert retention.assess(new)["units"] >= 1
    swept = retention.collect_garbage(new, grace=0, now=time.time() + 10)
    assert swept.get("skipped", 0) == 0 and swept["removed"] >= 1 and vault.blobs.find(orphan.sha256) is None


def test_an_old_build_rewriting_the_gone_list_does_not_freeze_the_vault_when_the_new_build_returns(agy, monkeypatch):
    _twelve(agy)
    _delete_all(agy)
    vault = agy.world.vault
    start = time.time()
    retention.assess(vault, now=start)
    assert gone_watch.frozen(vault.root) is None
    agy_file = vault.root / K.GONE_AGY_FILE
    kept = agy_file.read_bytes()
    (vault.root / K.SUMMARIES_FILE).unlink(missing_ok=True)
    with monkeypatch.context() as patch:
        patch.setattr(M, "HOMES", OLD_HOMES)
        retention.assess(Vault(vault.root), now=start + 7200)
    agy_file.write_bytes(kept)
    (vault.root / K.SUMMARIES_FILE).unlink(missing_ok=True)
    retention.assess(Vault(vault.root), now=start + 14400)
    assert gone_watch.frozen(vault.root) is None


def test_a_real_mass_loss_of_agy_conversations_still_freezes_the_vault(agy):
    _twelve(agy)
    vault = agy.world.vault
    start = time.time()
    retention.assess(vault, now=start)
    assert gone_watch.frozen(vault.root) is None and (vault.root / K.GONE_AGY_FILE).exists()
    _delete_all(agy)
    retention.assess(vault, now=start + 60)
    frozen = gone_watch.frozen(vault.root)
    assert frozen is not None and frozen["count"] == 12


def _rebuild(agy, db: Path, rows: int) -> None:
    agy.close()
    agy.live.clear()
    for suffix in ("", "-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)
    conn = sqlite3.connect(db)
    conn.execute("create table steps (n integer, body text)")
    conn.executemany("insert into steps values (?, 'x')", [(i,) for i in range(rows)])
    conn.commit()
    conn.close()


def _kept(agy) -> List[str]:
    store = agy.world.vault.manifests
    return [p for p in store.point_ids(AGY_ID) if store.is_kept(AGY_ID, p)]


def test_a_database_recreated_empty_keeps_the_only_good_copy(agy, tmp_path):
    _t, db = agy.conversation(rows=50)
    vault = agy.world.vault
    vault.capture(agy.plan(), Identity(), "follow")
    first = vault.manifests.point_ids(AGY_ID)[-1]
    _rebuild(agy, db, 0)
    assert vault.capture(agy.plan(), Identity(), "follow").status == "written"
    ids = vault.manifests.point_ids(AGY_ID)
    assert len(ids) == 2 and ids[0] == first and _kept(agy) == [first]
    points.restore_point(vault, AGY_ID, first, {HOME_AGY: tmp_path / "t"})
    assert rows_in(tmp_path / "t" / "conversations" / f"{AGY_ID}.db") == 50


def test_normal_growth_keeps_nothing(agy):
    _t, db = agy.conversation(rows=3)
    vault = agy.world.vault
    vault.capture(agy.plan(), Identity(), "follow")
    agy.add_rows(AGY_ID, 40)
    assert vault.capture(agy.plan(), Identity(), "follow").status == "written"
    assert _kept(agy) == [] and len(vault.manifests.point_ids(AGY_ID)) == 1
