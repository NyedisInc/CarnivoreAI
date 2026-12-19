
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.python.deepsearch.helpers import build_world, cq, drain, go_ready, scan, teardown
from tests.python.transcript_source.helpers import CONV

from src.core import claude_transcript_correlate
from src.core.agy import transcripts as agy_transcripts
from src.core.db import connect
from src.core.deepsearch import constants as K
from src.core.deepsearch import context, extract, fallback_hook as fb, grouped, peer_air_gap, vault_lane
from src.core.deepsearch.cache import db as cache_db
from src.core.deepsearch.pipeline_plugin import DEEPSEARCH
from src.core.transcript_manifest import condition, refresh
from src.plugins.save.fallback import BackupTranscripts
from src.plugins.save.vault import units
from src.plugins.save.vault.identity import Identity
from src.plugins.save.vault.store import Vault

AGY_ID = "547ee33e-2605-466d-a37e-10594ff9b4d3"
WORD = "capybaraprotocol"
LOGS = ".system_generated/logs"


def agy_lines(word: str = WORD) -> bytes:
    user = {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-15T22:08:58Z",
            "content": f"<USER_REQUEST>\nplease explain the {word}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>time</ADDITIONAL_METADATA>"}
    model = {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-15T22:09:00Z", "content": f"the {word} is a rodent plan"}
    return b"".join(json.dumps(r).encode() + b"\n" for r in (user, model))


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    world = build_world(tmp_path, monkeypatch)
    home = tmp_path / "agy-home"
    (home / "brain").mkdir(parents=True)
    monkeypatch.setattr(agy_transcripts, "AGY_HOME", home)
    monkeypatch.setattr(refresh, "_codex_session_roots", lambda codex_home: ())
    monkeypatch.setattr(claude_transcript_correlate, "default_projects_dir", lambda: world["corpus"])
    vault_root = tmp_path / "vault"
    vault_root.mkdir()
    (vault_root / "VAULT.json").write_text('{"format": 1}')
    vault_lane.reset()
    fb.end_boot()
    built = SimpleNamespace(world=world, home=home, vault=Vault(vault_root), source=None,
                            sources=units.Sources((world["corpus"],), tmp_path / "no-codex", world["state"], (), home))
    built.source = BackupTranscripts(lambda: built.vault)
    yield built
    fb.unregister("vault")
    fb.end_boot()
    vault_lane.reset()
    teardown()


def write_agy(rig, with_session: bool = True) -> Path:
    transcript = rig.home / "brain" / AGY_ID / LOGS / "transcript.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_bytes(agy_lines())
    if with_session:
        with closing(connect(rig.world["db"], create=False)) as conn:
            conn.execute(
                "INSERT INTO sessions (session_uuid, tmux_socket, tmux_name, tmux_created_epoch, working_dir, origin, lifecycle, "
                "claude_session_uuid, agent_type, agent_family, created_at, updated_at, title) VALUES "
                "('sess-agy','cloude','cloude_g',222,'/work/agy','created','stopped',?,'agy-main','custom','2026-12-01','2026-12-01','capy work')",
                (AGY_ID,))
    return transcript


def delete_conversation(rig) -> None:
    for path in sorted((rig.home / "brain" / AGY_ID).rglob("*"), reverse=True):
        path.unlink() if path.is_file() or path.is_symlink() else path.rmdir()
    (rig.home / "brain" / AGY_ID).rmdir()


def deliver(rig) -> None:
    record = condition.run_scan(rig.world["state"], claude_roots=(rig.world["corpus"],), codex_home=None)
    assert record["status"] == "ok", record
    drain(rig.world)
    go_ready(rig.world)


def groups(rig, words: str):
    with closing(cache_db.reader(rig.world["state"])) as conn:
        return grouped.search_grouped(conn, rig.world["state"], words, overrides={})["groups"]


def test_the_plugin_reads_agy_and_an_agy_transcript_is_found_by_search(rig):
    assert DEEPSEARCH.reads("agy") and DEEPSEARCH.reads("claude") and DEEPSEARCH.reads("codex")
    write_agy(rig)
    deliver(rig)
    (group,) = groups(rig, WORD)
    assert group["conversation_id"] == AGY_ID and group["family"] == "agy"
    assert {hit["kind"] for hit in group["hits"]} >= {"user", "assistant"} and all(hit["from_backup"] is False for hit in group["hits"])
    assert WORD in group["hits"][0]["snippet"].replace("\x02", "").replace("\x03", "")
    assert group["hits"][0]["at"] == "2026-12-15T22:08:58Z" or group["hits"][0]["at"] == "2026-12-15T22:09:00Z"
    assert "<USER_REQUEST>" not in group["hits"][0]["snippet"]


def test_claude_results_are_the_same_with_agy_indexed_beside_them(rig):
    scan(rig.world)
    drain(rig.world)
    go_ready(rig.world)
    def shape(found):
        return [{**{k: v for k, v in g.items() if k not in ("last_active", "hits")},
                 "hits": sorted(({k: v for k, v in h.items() if k != "score"} for h in g["hits"]), key=lambda h: h["line"])} for g in found]

    before = shape(groups(rig, "wombatmain"))
    write_agy(rig)
    deliver(rig)
    after = shape(groups(rig, "wombatmain"))
    assert before and after == before
    assert [g["family"] for g in after] == ["claude"]
    assert groups(rig, "quokkaone") and groups(rig, WORD)[0]["conversation_id"] == AGY_ID


def test_adding_the_family_does_not_drop_or_rebuild_the_existing_index(rig):
    scan(rig.world)
    drain(rig.world)
    go_ready(rig.world)
    live_sql = f"SELECT id, path, family, indexed_offset, base_point_id FROM {K.LIVE_TABLE} ORDER BY id"
    rows_sql = f"SELECT COUNT(*), SUM(length(CAST(rowid AS TEXT))) FROM {K.ROWS_TABLE}"
    before_live, before_rows = cq(rig.world, live_sql), cq(rig.world, rows_sql)
    meta = cq(rig.world, f"SELECT state, built_at FROM {K.CACHE_META_TABLE}")
    write_agy(rig)
    deliver(rig)
    after_live = cq(rig.world, live_sql)
    assert after_live[:len(before_live)] == before_live
    assert [r[2] for r in after_live[len(before_live):]] == ["agy"]
    assert cq(rig.world, f"SELECT state, built_at FROM {K.CACHE_META_TABLE}") == meta
    assert cq(rig.world, rows_sql)[0][0] > before_rows[0][0]
    from src.core.deepsearch.pipeline_plugin import SCHEMA_VERSION
    assert SCHEMA_VERSION == 3


def test_an_agy_transcript_records_no_folder_so_the_peer_gate_withholds_it(rig):
    write_agy(rig)
    deliver(rig)
    assert cq(rig.world, f"SELECT COUNT(*) FROM {K.FOLDERS_TABLE} f JOIN {K.LIVE_TABLE} l ON l.id = f.live_id WHERE l.family = 'agy'") == [(0,)]
    meta = {AGY_ID: {"project_id": None, "working_dir": "/work/agy"}}
    with closing(cache_db.reader(rig.world["state"])) as conn:
        conn.row_factory = sqlite3.Row
        on = peer_air_gap.PeerGate(frozenset({999}), ("/secret/place",))
        assert on.admitted(conn, meta) == set()
        off = peer_air_gap.PeerGate(frozenset(), ())
        assert off.admitted(conn, meta) == {AGY_ID}


def test_a_conversation_that_lives_only_in_the_vault_is_searchable_and_opens(rig):
    transcript = write_agy(rig)
    deliver(rig)
    plan = units.Scanner(rig.sources).plan_agy(AGY_ID)
    assert rig.vault.capture(plan, Identity(session_uuid="sess-agy"), "backfill").status == "written"
    fb.register("vault", rig.source)
    delete_conversation(rig)
    assert not transcript.exists()
    vault_lane._last_listing = float("-inf")
    deliver(rig)
    (group,) = groups(rig, WORD)
    assert group["conversation_id"] == AGY_ID and group["family"] == "agy"
    assert group["hits"] and all(hit["from_backup"] is True for hit in group["hits"])
    assert WORD in group["hits"][0]["snippet"].replace("\x02", "").replace("\x03", "")
    assert cq(rig.world, f"SELECT DISTINCT base_point_id FROM {K.LIVE_TABLE} WHERE family = 'agy'") == [("vault",)]
    with closing(cache_db.reader(rig.world["state"])) as conn:
        file = context.find_file(conn, AGY_ID, "conversation")
        window = context.window(file, {}, [], line=1)
    assert file.from_backup and file.family == "agy"
    assert [m["text"] for m in window["messages"]][0].strip() == f"please explain the {WORD}"


def test_a_vault_only_conversation_is_found_even_with_no_session_row(rig):
    write_agy(rig, with_session=False)
    deliver(rig)
    plan = units.Scanner(rig.sources).plan_agy(AGY_ID)
    rig.vault.capture(plan, Identity(session_uuid="sess-agy", title="capy work"), "backfill")
    fb.register("vault", rig.source)
    delete_conversation(rig)
    vault_lane._last_listing = float("-inf")
    deliver(rig)
    (group,) = groups(rig, WORD)
    assert (group["family"], group["session"]) == ("agy", "capy work") and group["hits"][0]["from_backup"] is True


def test_the_agy_record_identity_reads_created_at_and_claude_still_reads_timestamp():
    assert extract.record_identity(b'{"created_at":"2026-12-15T22:09:00Z"}', "agy")[0] == "2026-12-15T22:09:00Z"
    assert extract.record_identity(b'{"timestamp":"2026-10-12T14:03:00Z","uuid":"u1","created_at":"x"}')[0] == "2026-10-12T14:03:00Z"
    assert extract.record_identity(b'{"created_at":"x"}')[0] is None
