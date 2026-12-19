
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest
from fastapi import HTTPException

from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes, restore_routes
from src.plugins.save.offload.ledger import Ledger
from tests.python.cplugs.save.agy_helpers import AGY_ID, LOGS, agy, rows_in  # noqa: F401
from tests.python.cplugs.save.offload.agy_offload_helpers import FakeLsof, closed_conversation, install, lsof, tree_of  # noqa: F401


@pytest.fixture
def world(agy, monkeypatch, tmp_path):
    db = closed_conversation(agy)
    env = install(agy, monkeypatch, tmp_path)
    return agy, db, env["ledger"]


def refusal(agy) -> dict:
    with pytest.raises(HTTPException) as caught:
        offload_routes._run("S1", False)
    assert caught.value.status_code == 409
    return caught.value.detail


def test_an_old_agy_conversation_is_offloaded_into_holding_and_restored_whole(world, lsof):
    agy, db, ledger = world
    before = tree_of(agy.home)
    out = offload_routes._run("S1", False)
    assert [c.status for c in out.conversations] == ["offloaded"]
    assert not (agy.home / "brain" / AGY_ID).exists() and not db.exists()
    held = agy.world.state / C.HOLDING_DIRNAME / AGY_ID / "agy"
    assert (held / "conversations" / f"{AGY_ID}.db").is_file() and (held / "brain" / AGY_ID / LOGS / "transcript.jsonl").is_file()
    entry = ledger.get(AGY_ID)
    assert entry is not None and entry.state == C.STATE_OFFLOADED and entry.family == "agy"
    back = restore_routes.run_restore(None, AGY_ID, False)
    assert [c.status for c in back.conversations] == ["written"]
    after = tree_of(agy.home)
    assert {k: v for k, v in after.items() if k.startswith("brain/")} == {k: v for k, v in before.items() if k.startswith("brain/")}
    assert rows_in(db) == 5
    assert ledger.get(AGY_ID) is None and not (agy.world.state / C.HOLDING_DIRNAME / AGY_ID).exists()
    assert sorted(os.listdir(db.parent)) == [db.name]
