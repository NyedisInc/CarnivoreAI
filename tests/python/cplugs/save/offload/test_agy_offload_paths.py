
from __future__ import annotations

import json
import os
import shutil
import time

import pytest

from src.plugins.save.offload import batch, batch_routes, purge
from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes, reconcile, restore_chain, restore_routes
from src.plugins.save.offload.homes import claude_homes
from src.plugins.save.offload.ledger import Ledger
from src.plugins.save.vault import units
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk import transcript_files as tf
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import ChainSnapshot, SessionFacts
from tests.python.cplugs.save.agy_helpers import AGY_ID, agy, rows_in  # noqa: F401
from tests.python.cplugs.save.offload.agy_offload_helpers import closed_conversation, install, lsof, tree_of  # noqa: F401
from tests.python.cplugs.save.offload.fleet import store_settings
from tests.python.cplugs.save.offload.test_agy_offload import world  # noqa: F401

FORTY_DAYS = 40 * 86400


def test_a_conversation_whose_holding_folder_is_gone_comes_back_whole_from_the_vault_alone(world, lsof):
    agy, db, ledger = world
    before = tree_of(agy.home)
    offload_routes._run("S1", False)
    shutil.rmtree(agy.world.state / C.HOLDING_DIRNAME)
    back = restore_routes.run_restore(None, AGY_ID, False)
    assert [c.status for c in back.conversations] == ["written"]
    after = tree_of(agy.home)
    assert {k: v for k, v in after.items() if k.startswith("brain/")} == {k: v for k, v in before.items() if k.startswith("brain/")}
    assert rows_in(db) == 5 and ledger.get(AGY_ID) is None


def test_the_held_copy_comes_back_byte_for_byte_when_it_is_still_the_points(world, lsof):
    agy, db, ledger = world
    before = tree_of(agy.home)
    offload_routes._run("S1", False)
    restore_routes.run_restore(None, AGY_ID, False)
    assert tree_of(agy.home) == before


def test_an_older_build_meeting_an_agy_ledger_entry_deletes_and_moves_nothing(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    held_before = tree_of(agy.world.state / C.HOLDING_DIRNAME)
    entry = ledger.get(AGY_ID)
    old_homes = claude_homes([agy.world.projects])
    assert old_homes.get("agy") is None
    ledger.update(AGY_ID, state=C.STATE_OFFLOADING)
    outcome = reconcile.reconcile(agy.world.vault, ledger, old_homes)
    assert outcome[AGY_ID] in (reconcile.OUTCOME_FAILED, reconcile.OUTCOME_OFFLOADED)
    assert tree_of(agy.world.state / C.HOLDING_DIRNAME) == held_before
    assert not db.exists() and ledger.get(AGY_ID) is not None
    ledger.update(AGY_ID, state=C.STATE_OFFLOADED, error="")
    assert purge.is_due(ledger.get(AGY_ID), entry.offloaded_at + 3 * 86400) is False
    assert tree_of(agy.world.state / C.HOLDING_DIRNAME) == held_before
