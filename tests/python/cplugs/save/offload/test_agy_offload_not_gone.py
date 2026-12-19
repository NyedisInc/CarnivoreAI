
from __future__ import annotations

import time
import uuid
from typing import List

import structlog

from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes, restore_routes
from src.plugins.save.offload.ledger import Ledger
from src.plugins.save.vault import follow, gone_watch, health, retention, units
from src.plugins.save.vault.identity import Identity
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import ChainSnapshot, SessionFacts
from tests.python.cplugs.save.agy_helpers import AGY_ID, agy  # noqa: F401
from tests.python.cplugs.save.offload.agy_offload_helpers import LONG_AGO, age_everything, closed_conversation, install, lsof  # noqa: F401
from tests.python.cplugs.save.offload.test_agy_offload import world  # noqa: F401


def _many(agy, monkeypatch, tmp_path, count: int) -> List[str]:
    ids = [str(uuid.uuid4()) for _ in range(count)]
    for conv in ids:
        agy.conversation(conv, rows=2)
    agy.close()
    agy.live.clear()
    age_everything(agy)
    for conv in ids:
        agy.world.vault.capture(agy.plan(conv), Identity(), "backfill")
    install(agy, monkeypatch, tmp_path)
    snapshot = ChainSnapshot(tuple(SessionFacts(f"S{i}", f"s{i}", 1, "local", "stopped", "closed_by_user", False, False, conv, LONG_AGO) for i, conv in enumerate(ids)), {})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot)
    return ids


def test_offloading_many_agy_conversations_raises_no_mass_gone_alarm_and_no_freeze(agy, monkeypatch, tmp_path, lsof):
    ids = _many(agy, monkeypatch, tmp_path, 12)
    vault = agy.world.vault
    start = time.time()
    retention.assess(vault, now=start)
    for i in range(12):
        offload_routes._run(f"S{i}", False)
    assert not any((agy.home / "brain" / conv).exists() for conv in ids)
    retention.assess(vault, now=start + 60)
    assert gone_watch.frozen(vault.root) is None and retention.read_state(vault.root).get("mass_gone") is None


def test_an_offloaded_agy_conversation_is_neither_uncovered_nor_on_disk_and_its_points_stay(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    vault = agy.world.vault
    engine = follow.Engine(lambda: vault, agy.world.state, lambda: agy.sources, rows=lambda: [], throttle=Throttle(sleep=lambda s: None))
    engine.run_slice()
    record = health.read(agy.world.state)
    assert record["on_disk"] == 0 and record["uncovered"] == 0
    points_before = vault.manifests.point_ids(AGY_ID)
    retention.assess(vault, lambda: 1)
    assert vault.manifests.point_ids(AGY_ID) == points_before and points_before
    assert not (agy.world.state / "vault-frozen.json").exists()


def test_offload_and_restore_raise_no_lost_rows_warning_and_make_no_second_point(world, lsof):
    agy, db, ledger = world
    vault = agy.world.vault
    before = vault.manifests.point_ids(AGY_ID)
    offload_routes._run("S1", False)
    restore_routes.run_restore(None, AGY_ID, False)
    engine = follow.Engine(lambda: vault, agy.world.state, lambda: agy.sources, rows=lambda: [], throttle=Throttle(sleep=lambda s: None))
    with structlog.testing.capture_logs() as logs:
        engine.run_slice()
        engine.run_slice()
    assert not [e for e in logs if e.get("event") == "vault_agy_database_lost_rows"]
    assert vault.manifests.point_ids(AGY_ID) == before
    assert not list(vault.manifests.unit_dir(AGY_ID).glob("*.keep"))
