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



def test_a_conversation_is_its_brain_folder_and_its_database_and_nothing_else(agy):
    agy.conversation()
    plans = units.scan_all(agy.sources)
    assert set(plans) == {AGY_ID}
    plan = plans[AGY_ID]
    assert plan.family == "agy" and plan.kind == "conversation" and plan.conversation_id == AGY_ID
    rels = {f.rel: f for f in plan.files}
    assert set(rels) == {f"brain/{AGY_ID}/{LOGS}/transcript.jsonl", f"brain/{AGY_ID}/{LOGS}/transcript_full.jsonl",
                         f"brain/{AGY_ID}/{LOGS}/chunks/transcript/00000000.jsonl", f"brain/{AGY_ID}/scratch/notes.md", f"conversations/{AGY_ID}.db"}
    assert {f.home for f in plan.files} == {HOME_AGY}
    assert rels[f"brain/{AGY_ID}/{LOGS}/transcript.jsonl"].role == K.ROLE_TRANSCRIPT
    assert rels[f"conversations/{AGY_ID}.db"].role == K.ROLE_AGY_DB
    assert plan.main_path() == rels[f"brain/{AGY_ID}/{LOGS}/transcript.jsonl"].path
    assert not any("settings" in r or "history" in r or "mcp_config" in r or "installation" in r or r.endswith(("-wal", "-shm")) for r in rels)


def test_links_are_never_followed_and_ids_must_be_uuids(agy, tmp_path):
    agy.conversation()
    secret = tmp_path / "outside.txt"
    secret.write_text("secret")
    brain = agy.home / "brain" / AGY_ID
    (brain / "scratch" / "link.txt").symlink_to(secret)
    (brain / "linked-dir").symlink_to(tmp_path)
    (agy.home / "brain" / OTHER_ID).symlink_to(brain)
    (agy.home / "brain" / "not-a-uuid" / LOGS).mkdir(parents=True)
    (agy.home / "brain" / "not-a-uuid" / LOGS / "transcript.jsonl").write_bytes(transcript_lines())
    plans = units.scan_all(agy.sources)
    assert set(plans) == {AGY_ID}
    assert not any("link" in f.rel for f in plans[AGY_ID].files)
    assert agy.plan(OTHER_ID) is None and agy.plan("not-a-uuid") is None and agy.plan("../etc") is None


def test_no_agy_home_means_no_agy_unit_and_no_error(tmp_path):
    world = World(tmp_path)
    world.write_conversation(jsonl(5))
    for sources in (world.sources, Sources((world.projects,), world.codex, world.state, (), tmp_path / "no-such-agy")):
        assert set(units.scan_all(sources)) == {CONV}
    assert units.plan_for(Sources((world.projects,), world.codex, world.state, (), tmp_path / "none"), AGY_ID, "agy") is None


def test_claude_and_codex_plans_are_the_same_with_or_without_an_agy_home(agy):
    world = agy.world
    world.write_conversation(jsonl(5))
    world.write_codex(jsonl(4))
    agy.conversation()
    without = units.scan_all(world.sources)
    with_agy = {u: p for u, p in units.scan_all(agy.sources).items() if u != AGY_ID}
    assert set(without) == set(with_agy)
    for unit in without:
        assert [(f.path, f.role, f.home, f.rel) for f in without[unit].files] == [(f.path, f.role, f.home, f.rel) for f in with_agy[unit].files]
        assert (without[unit].family, without[unit].kind) == (with_agy[unit].family, with_agy[unit].kind)
    assert {p.family for p in without.values()} <= {"claude", "codex"}



def test_a_live_wal_database_is_copied_by_online_backup_not_by_raw_bytes(agy, tmp_path):
    _transcript, db = agy.conversation(rows=7)
    assert os.path.getsize(str(db) + "-wal") > 0
    assert rows_in_main_file_only(db) == 0
    assert agy.world.vault.capture(agy.plan(), Identity(), "follow").status == "written"
    manifest = agy.world.vault.manifests.newest(AGY_ID)
    entry = next(f for f in manifest.files if f.role == K.ROLE_AGY_DB)
    assert entry.source_path == str(db) and entry.mode == 0o600
    target = tmp_path / "restored-home"
    done = points.restore_point(agy.world.vault, AGY_ID, manifest.point_id, {HOME_AGY: target})
    assert done.status == "written"
    assert rows_in(target / "conversations" / f"{AGY_ID}.db") == 7


def test_an_unchanged_conversation_makes_no_second_point(agy):
    agy.conversation()
    first = agy.world.vault.capture(agy.plan(), Identity(), "follow")
    time.sleep(1.1)
    second = agy.world.vault.capture(agy.plan(), Identity(), "follow")
    third = agy.world.vault.capture(agy.plan(), Identity(), "follow")
    assert (first.status, second.status, third.status) == ("written", "unchanged", "unchanged")
    assert len(agy.world.vault.manifests.point_ids(AGY_ID)) == 1


def test_a_snapshot_of_an_unchanged_database_is_byte_identical(agy, tmp_path):
    _t, db = agy.conversation()
    from src.plugins.save.vault import sidedb

    first, second = tmp_path / "a.db", tmp_path / "b.db"
    sidedb.snapshot(db, first)
    time.sleep(1.1)
    sidedb.snapshot(db, second)
    assert sha(first) == sha(second)


def test_a_commit_that_only_reached_the_wal_makes_the_conversation_capturable_again(agy):
    _t, db = agy.conversation(rows=2)
    vault = agy.world.vault
    vault.capture(agy.plan(), Identity(), "follow")
    newest = vault.manifests.newest(AGY_ID)
    assert follow.needs_capture(agy.plan(), newest) is False
    main_before = os.stat(db)
    time.sleep(0.05)
    agy.add_rows(AGY_ID, 4)
    assert (os.stat(db).st_size, os.stat(db).st_mtime_ns) == (main_before.st_size, main_before.st_mtime_ns)
    assert follow.needs_capture(agy.plan(), newest) is True
    assert vault.capture(agy.plan(), Identity(), "follow").status == "written"


def test_a_database_that_fails_to_copy_is_not_recorded_and_the_older_copy_stays(agy):
    _t, db = agy.conversation()
    vault = agy.world.vault
    assert vault.capture(agy.plan(), Identity(), "follow").status == "written"
    old = vault.manifests.newest(AGY_ID)
    agy.close()
    for suffix in ("-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)
    db.write_bytes(b"this is not a sqlite database" * 100)
    outcome = vault.capture(agy.plan(), Identity(), "follow")
    assert outcome.failures and any("agy" in f or ".db" in f for f in outcome.failures)
    assert vault.manifests.point_ids(AGY_ID) == [old.point_id]
    kept = next(f for f in vault.manifests.newest(AGY_ID).files if f.role == K.ROLE_AGY_DB)
    assert kept.sha256 == next(f for f in old.files if f.role == K.ROLE_AGY_DB).sha256


def test_the_staging_copy_is_removed_and_nothing_is_written_into_the_agy_home(agy):
    agy.conversation()
    before = sorted(str(p) for p in agy.home.rglob("*"))
    agy.world.vault.capture(agy.plan(), Identity(), "follow")
    after = sorted(str(p) for p in agy.home.rglob("*"))
    assert [p for p in after if p not in before] == []
    staging = agy.world.vault.root / ".staging" / agy_ingest.STAGING_NAME
    assert not staging.exists() or list(staging.iterdir()) == []



def test_the_point_is_listed_as_an_agy_point_with_its_turns_and_prompt(agy):
    agy.conversation()
    agy.world.vault.capture(agy.plan(), Identity(session_uuid="sess-1"), "kill")
    listed = points.list_points(agy.world.vault, AGY_ID)
    assert len(listed) == 1
    point = listed[0]
    assert point["agent_family"] == "agy" and point["conversation_id"] == AGY_ID and point["session_uuid"] == "sess-1"
    assert point["turns"] == 1 and point["digest"]["first_prompt"] == PROMPT and point["digest"]["started_at"] == "2026-12-15T22:08:58+00:00"
    assert points.SessionIndex().conversations(agy.world.vault, "sess-1") == [AGY_ID]


def test_the_agy_digest_reads_the_prompt_inside_user_request_and_leaves_claude_alone():
    out = agy_digest.chunk_digest(transcript_lines("fix the build"))
    assert out["t"] == 1 and out["f"] == "fix the build" and out["n"] == 2 and out["a"] == "2026-12-15T22:08:58Z" and out["z"] == "2026-12-15T22:09:00Z"
    assert agy_digest.chunk_digest(b"not json\n{bad\n")["t"] == 0
    from src.plugins.save.vault import digest

    claude = digest.chunk_digest(b'{"type":"user","timestamp":"2026-01-01T00:00:00Z","message":{"content":"hi"}}\n')
    assert claude["t"] == 1 and claude["a"] == "2026-01-01T00:00:00Z"
