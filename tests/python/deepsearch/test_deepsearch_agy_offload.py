
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from src.core.deepsearch import fallback_hook as fb
from src.core.deepsearch import hit_offloaded, vault_lane
from src.core.deepsearch.cache import db as cache_db
from src.plugins.save.offload import agy_live, report, run
from src.plugins.save.offload import constants as C
from src.plugins.save.offload.eligibility import Evaluator
from src.plugins.save.offload.homes import claude_homes
from src.plugins.save.offload.ledger import Ledger
from src.plugins.save.vault import units
from src.plugins.save.vault.identity import Identity
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.deepsearch.test_deepsearch_agy import AGY_ID, WORD, deliver, groups, rig, write_agy  # noqa: F401


def test_an_offloaded_agy_conversation_is_still_found_from_the_vault_and_marked_offloaded(rig, monkeypatch, tmp_path):
    transcript = write_agy(rig, with_session=False)
    db = rig.home / "conversations" / f"{AGY_ID}.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("create table steps (idx integer primary key, body text)")
        conn.execute("insert into steps values (0, 'x')")
        conn.commit()
    old = time.time() - 3 * 86400
    for path in rig.home.rglob("*"):
        if path.is_file():
            os.utime(path, (old, old))
    deliver(rig)
    assert groups(rig, WORD)[0]["hits"][0]["from_backup"] is False
    vault = rig.vault
    assert vault.capture(units.Scanner(rig.sources).plan_agy(AGY_ID), Identity(), "backfill").status == "written"
    fb.register("vault", rig.source)
    monkeypatch.setattr(agy_live, "_run_lsof", lambda paths: (1, ""))
    monkeypatch.setenv("HOME", str(tmp_path / "fakehome"))
    state, sources = rig.world["state"], rig.sources
    running = RunningScan(frozenset(), 0)
    snapshot = ChainSnapshot((SessionFacts("S1", "agy", 1, "local", "stopped", "closed_by_user", False, False, AGY_ID, old),), {})
    holding = state / C.HOLDING_DIRNAME
    ledger = Ledger(vault.root, state)
    result = run.offload_session("S1", evaluator=Evaluator(snapshot, running, units.Scanner(sources), vault, time.time()), ready=report.readiness([rig.world["corpus"]], running, holding),
                                 vault=vault, scanner=units.Scanner(sources), ledger=ledger, holding_root=holding, running_now=lambda: running,
                                 homes=claude_homes([rig.world["corpus"]], rig.home))
    assert [c.status for c in result.conversations] == ["offloaded"] and not transcript.exists() and not db.exists()
    vault_lane._last_listing = float("-inf")
    deliver(rig)
    (group,) = groups(rig, WORD)
    assert group["conversation_id"] == AGY_ID and all(hit["from_backup"] is True for hit in group["hits"])
    hit_offloaded.attach(state, [group])
    assert group["offloaded"] is True and group["offloaded_at"]
