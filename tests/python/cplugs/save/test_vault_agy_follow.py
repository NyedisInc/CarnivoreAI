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



def test_a_lifecycle_save_of_an_agy_row_is_captured_as_agy(agy, monkeypatch):
    agy.conversation()
    monkeypatch.setattr(vault_agy, "profile_is_agy", lambda profile: profile == "agy-main")
    save = save_triggers.LifecycleSave("kill", AGY_ID, "sess-9", "custom", {"wrapper": "agy-main"})
    assert capture_hook.vault_family(save) == "agy"
    assert capture_hook.vault_family(save_triggers.LifecycleSave("kill", AGY_ID, "sess-9", "custom", {"wrapper": "some-other-cli"})) == "custom"
    assert capture_hook.vault_family(save_triggers.LifecycleSave("kill", CONV)) == "claude"
    assert capture_hook.vault_family(save_triggers.LifecycleSave("kill", CONV, family="codex")) == "codex"

    class Runtime:

        def vault(self):
            return agy.world.vault

        def sources(self):
            return agy.sources

    monkeypatch.setattr(capture_hook, "RUNTIME", Runtime())
    monkeypatch.setattr(capture_hook, "identity_of", lambda s: Identity(session_uuid=s.session_uuid))
    capture_hook.on_save(save)
    newest = agy.world.vault.manifests.newest(AGY_ID)
    assert newest is not None and newest.reason == "kill" and newest.family == "agy" and newest.session_uuid == "sess-9"


def test_the_engine_backfills_and_follows_agy_and_coverage_counts_it(agy):
    world = agy.world
    transcript, _db = agy.conversation(rows=2)
    world.write_conversation(jsonl(5))

    def rows() -> List[dict]:
        st = transcript.stat()
        return [{"path": str(transcript), "family": "agy", "kind": "conversation", "conversation_id": AGY_ID, "size": st.st_size,
                 "mtime_ns": st.st_mtime_ns, "status": "present", "dataless": 0, "gone_at": None}]

    engine = follow.Engine(lambda: world.vault, world.state, lambda: agy.sources, rows=rows, throttle=Throttle(sleep=lambda s: None))
    first = engine.run_slice()
    assert first.captured == 2 and sorted(world.vault.manifests.units()) == sorted([AGY_ID, CONV])
    record = health.read(world.state)
    assert record["on_disk"] == 2 and record["uncovered"] == 0
    assert world.vault.manifests.newest(AGY_ID).reason == "backfill"
    assert engine.run_slice().captured == 0
    time.sleep(0.05)
    with open(transcript, "ab") as handle:
        handle.write(json.dumps({"step_index": 2, "type": "USER_INPUT", "created_at": "2026-12-15T22:10:00Z",
                                 "content": "<USER_REQUEST>\nmore\n</USER_REQUEST>"}).encode() + b"\n")
    agy.add_rows(AGY_ID, 3)
    assert engine.run_slice().captured == 1
    newest = world.vault.manifests.newest(AGY_ID)
    assert newest.reason == "follow" and newest.main().length == transcript.stat().st_size


def test_an_agy_conversation_with_no_copy_is_counted_on_disk_and_uncovered(agy):
    world = agy.world
    agy.conversation()
    engine = follow.Engine(lambda: world.vault, world.state, lambda: agy.sources, throttle=Throttle(slice_seconds=0, sleep=lambda s: None))
    engine._sweep(world.vault, agy.sources, time.time())
    record = health.read(world.state)
    assert record["on_disk"] == 1 and record["uncovered"] == 1



def test_a_manifest_from_before_agy_still_reads_and_an_agy_manifest_round_trips(agy):
    world = agy.world
    world.write_conversation(jsonl(5))
    world.capture()
    old_json = world.vault.manifests.newest(CONV).as_json()
    assert old_json["family"] == "claude" and {f["home"] for f in old_json["files"]} == {"claude"}
    assert Manifest.from_json(json.loads(json.dumps(old_json))).as_json() == old_json
    legacy = {k: v for k, v in old_json.items() if k not in ("family", "kind")}
    assert Manifest.from_json(legacy).family == "claude"
    agy.conversation()
    world.vault.capture(agy.plan(), Identity(), "kill")
    agy_json = world.vault.manifests.newest(AGY_ID).as_json()
    assert agy_json["family"] == "agy" and {f["home"] for f in agy_json["files"]} == {"agy"}
    assert Manifest.from_json(json.loads(json.dumps(agy_json))).as_json() == agy_json


def test_the_crate_does_not_carry_an_agy_point_and_says_so():
    from src.core.deepsearch.fallback_hook import FallbackPoint
    from src.plugins.crate import backup_points
    from src.plugins.crate.vault_files import VaultWalk

    point = FallbackPoint(conversation_id=AGY_ID, point_id="20261215T170000Z-kill", reason="kill", created_epoch=1.0,
                          created_at="2026-12-15T17:00:00+00:00", family="agy", files=())
    walk = VaultWalk()
    backup_points._carry_all(walk, "save", AGY_ID, [point])
    assert walk.files == [] and any("agy" in w for w in walk.warnings)
