
from __future__ import annotations

import os
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from src.core.agy import launch as agy_launch
from src.plugins.save import offload_restore_port as port_module
from src.plugins.save.offload import agy_live, agy_offload_restore, alerts, batch, batch_card, batch_routes, purge, reconcile, restore_routes, run
from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes
from src.plugins.save.offload.homes import claude_homes
from src.plugins.save.vault.identity import Identity
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk import transcript_files as tf
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import ChainSnapshot, SessionFacts
from tests.python.cplugs.save.agy_helpers import AGY_ID, agy, rows_in  # noqa: F401
from tests.python.cplugs.save.offload.agy_offload_helpers import LONG_AGO, closed_conversation, install, lsof, tree_of  # noqa: F401
from tests.python.cplugs.save.offload.fleet import store_settings
from tests.python.cplugs.save.offload.test_agy_offload import refusal, world  # noqa: F401


def holding(agy) -> Path:
    return agy.world.state / C.HOLDING_DIRNAME


def held_db(agy) -> Path:
    return next(holding(agy).rglob("*.db"))



def test_a_handle_that_still_has_the_file_open_after_the_move_rolls_everything_back(world, lsof):
    agy, db, ledger = world
    lsof.open_when_in = [C.HOLDING_DIRNAME]
    before = tree_of(agy.home)
    body = refusal(agy)
    assert body["code"] == C.CODE_IN_USE and body["stuck"] == []
    assert tree_of(agy.home) == before and ledger.get(AGY_ID) is None and not [p for p in holding(agy).rglob("*") if p.is_file()]


def test_the_purge_keeps_a_held_database_that_differs_from_the_vault_and_one_that_is_open(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    entry = ledger.get(AGY_ID)
    due = entry.offloaded_at + 8 * 86400
    run_purge = lambda: purge.run_purge(agy.world.vault, ledger, holding(agy), now=due)  # noqa: E731
    lsof.open_paths.append(str(held_db(agy)))
    assert run_purge().purged == [] and held_db(agy).exists()
    lsof.open_paths.clear()
    lsof.fail = True
    assert run_purge().purged == [] and held_db(agy).exists()
    lsof.fail = False
    conn = sqlite3.connect(held_db(agy))
    table = conn.execute("select name from sqlite_master where type='table' limit 1").fetchone()[0]
    conn.execute(f"insert into {table} select * from {table} limit 1") if False else conn.execute(f"delete from {table} where rowid = (select min(rowid) from {table})")
    conn.commit()
    conn.close()
    result = run_purge()
    assert result.purged == [] and AGY_ID in result.held_newer and AGY_ID not in result.kept and held_db(agy).exists()
    assert ledger.get(AGY_ID).state == C.STATE_OFFLOADED


def test_a_held_database_that_equals_the_vault_is_purged_as_before(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    result = purge.run_purge(agy.world.vault, ledger, holding(agy), now=ledger.get(AGY_ID).offloaded_at + 8 * 86400)
    assert result.purged == [AGY_ID] and not (holding(agy) / AGY_ID).exists()



def test_a_different_database_on_disk_is_a_conflict_and_the_port_says_no(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.execute("create table steps (n integer, body text)")
    conn.commit()
    conn.close()
    got = port_module.OffloadRestore().restore_conversation(AGY_ID)
    assert not got.ok and got.status == "conflict" and "different database" in got.detail
    assert not (agy.home / "brain" / AGY_ID).exists() and rows_in(db) == 0
    entry = ledger.get(AGY_ID)
    assert entry.state == C.STATE_CONFLICT and held_db(agy).exists()


def test_a_held_database_that_no_longer_matches_the_point_stays_in_holding_and_the_vault_copy_comes_back(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    conn = sqlite3.connect(held_db(agy))
    table = conn.execute("select name from sqlite_master where type='table' limit 1").fetchone()[0]
    conn.execute(f"delete from {table} where rowid = (select min(rowid) from {table})")
    conn.commit()
    conn.close()
    out = restore_routes.run_restore(None, AGY_ID, False)
    assert [c.status for c in out.conversations] == ["written"] and rows_in(db) == 5
    entry = ledger.get(AGY_ID)
    assert entry is not None and entry.state == C.STATE_FAILED and held_db(agy).exists()



def test_a_crash_after_the_move_is_settled_as_offloaded_with_the_side_files_counted_and_never_undone_half_way(world, lsof, monkeypatch):
    agy, db, ledger = world
    Path(str(db) + "-wal").write_bytes(b"")
    Path(str(db) + "-shm").write_bytes(b"\0" * 32768)
    real = ledger.__class__.update

    class Crash(BaseException):
        pass

    def update(self, conv, **changes):
        if changes.get("state") == C.STATE_OFFLOADED:
            raise Crash()
        return real(self, conv, **changes)

    monkeypatch.setattr(ledger.__class__, "update", update)
    with pytest.raises(Crash):
        offload_routes._run("S1", False)
    monkeypatch.setattr(ledger.__class__, "update", real)
    homes = claude_homes([agy.world.projects], agy.home)
    assert reconcile.reconcile(agy.world.vault, ledger, homes) == {AGY_ID: reconcile.OUTCOME_OFFLOADED}
    assert ledger.get(AGY_ID).state == C.STATE_OFFLOADED and not db.exists()


def test_a_half_done_move_is_undone_including_the_side_files_and_the_conversation_can_be_offloaded_again(world, lsof):
    agy, db, ledger = world
    Path(str(db) + "-wal").write_bytes(b"")
    Path(str(db) + "-shm").write_bytes(b"\0" * 32768)
    before = tree_of(agy.home)
    offload_routes._run("S1", False)
    held = next(holding(agy).rglob("transcript_full.jsonl"))
    place = agy.home / "brain" / AGY_ID / ".system_generated" / "logs" / "transcript_full.jsonl"
    place.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(held), str(place))
    ledger.update(AGY_ID, state=C.STATE_OFFLOADING)
    out = reconcile.reconcile(agy.world.vault, ledger, claude_homes([agy.world.projects], agy.home))
    assert out == {AGY_ID: reconcile.OUTCOME_DROPPED}
    assert not [p for p in holding(agy).rglob("*") if p.is_file()]
    assert tree_of(agy.home) == before
    assert [c.status for c in offload_routes._run("S1", False).conversations] == ["offloaded"]



def _daily_world(agy, monkeypatch, tmp_path):
    monkeypatch.setattr(batch_routes, "RUNNER", batch.BatchRunner())
    monkeypatch.setattr(batch_routes, "make_pace", lambda: Throttle(sleep=lambda s: None))
    closed_conversation(agy)
    install(agy, monkeypatch, tmp_path)
    old = time.time() - 40 * 86400
    for path in agy.home.rglob("*"):
        if path.is_file():
            os.utime(path, (old, old))
    agy.world.vault.capture(agy.plan(), Identity(), "follow")
    snapshot = ChainSnapshot((SessionFacts("S1", "agy", 1, "local", "stopped", "closed_by_user", False, False, AGY_ID, time.time() - 60 * 86400),), {})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot)
    monkeypatch.setattr(tf, "state_dir", lambda: agy.world.state)
    store_settings(monkeypatch, offloadEnabled=True, offloadIdleDaily=True, offloadAgentDaily=True)


def test_neither_automatic_daily_run_takes_an_agy_session_but_the_owners_own_pick_does(agy, monkeypatch, tmp_path, lsof):
    _daily_world(agy, monkeypatch, tmp_path)
    assert C.AGY_IN_DAILY_RUNS is False
    assert batch_routes.start_idle_daily() is None
    assert (agy.home / "conversations" / f"{AGY_ID}.db").exists()
    assert [c.status for c in offload_routes._run("S1", False).conversations] == ["offloaded"]


def test_flipping_the_constant_lets_the_idle_run_take_agy(agy, monkeypatch, tmp_path, lsof):
    _daily_world(agy, monkeypatch, tmp_path)
    monkeypatch.setattr(C, "AGY_IN_DAILY_RUNS", True)
    started = batch_routes.start_idle_daily()
    assert started is not None and batch_routes.RUNNER.join(timeout=60)
    assert batch_routes.read_batch(started.id).offloaded == 1



def test_the_guard_sits_after_the_shell_profile_and_a_database_only_conversation_is_not_refused():
    from src.config.launch_profiles import AgentDefinition
    from src.core.launch_profiles.agent_resume import resume_command
    from src.core.shell_init import rc_prefixed

    from src.core.launch_profiles.launch_shell import launch_shell

    agent = AgentDefinition(process="agy", rules="agy", resume="agy --conversation {id}")
    command = resume_command(agent, AGY_ID, ["agy"])
    wrapped = rc_prefixed(command)
    sh = launch_shell()
    rc_marker = sh.rc[0] if sh.rc else "-ic"
    assert wrapped.index(rc_marker) < wrapped.index(agy_launch.GUARD_MARK) < wrapped.index("agy --conversation")
    assert "brain" not in command and f"conversations/{AGY_ID}.db" in command
    assert agy_launch.wrap_command(type("P", (), {"agent": {"process": "agy"}})(), command, None).count(agy_launch.GUARD_MARK) == 1
    assert agy_launch.resume_guard(f"agy --conversation {AGY_ID}").startswith(f"{agy_launch.GUARD_MARK}[ -f ")


def test_a_launch_that_starts_while_the_files_move_rolls_the_move_back(world, lsof, monkeypatch):
    import json

    from src.plugins.save.offload import move

    agy, db, ledger = world
    real = move.move_to_holding

    def moving(*args, **kwargs):
        out = real(*args, **kwargs)
        bridge = agy.world.state / "agy-state"
        bridge.mkdir(parents=True, exist_ok=True)
        (bridge / f"{os.getpid()}.json").write_text(json.dumps({"conversation_id": AGY_ID, "agent_state": "idle"}))
        return out

    monkeypatch.setattr(move, "move_to_holding", moving)
    before = tree_of(agy.home)
    body = refusal(agy)
    assert body["code"] == C.CODE_IN_USE and tree_of(agy.home) == before and ledger.get(AGY_ID) is None



def _different_database(db: Path) -> None:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.execute("create table steps (n integer, body text)")
    conn.execute("insert into steps values (1, 'someone else')")
    conn.commit()
    conn.close()


def _edit_held(agy) -> None:
    conn = sqlite3.connect(held_db(agy))
    table = conn.execute("select name from sqlite_master where type='table' limit 1").fetchone()[0]
    conn.execute(f"delete from {table} where rowid = (select min(rowid) from {table})")
    conn.commit()
    conn.close()


def test_a_database_that_appears_between_the_two_checks_is_a_conflict_and_the_held_copy_stays(world, lsof, monkeypatch):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    real = restore_chain_conflicts = agy_offload_restore.agy_restore.conflicts
    calls = []

    def racing(plan):
        out = real(plan)
        calls.append(1)
        if len(calls) == 1:
            _different_database(db)
        return out

    monkeypatch.setattr(agy_offload_restore.agy_restore, "conflicts", racing)
    got = port_module.OffloadRestore().restore_conversation(AGY_ID)
    assert not got.ok and got.status == "conflict" and "appeared" in got.detail, got
    assert held_db(agy).exists() and ledger.get(AGY_ID) is not None
    assert sqlite3.connect(db).execute("select body from steps").fetchone()[0] == "someone else"


def test_a_newer_held_copy_has_its_own_alert_that_a_purge_does_not_clear_until_the_copy_is_gone(world, lsof):
    from src.core.backup_health import constants as K
    from src.core.backup_health import vault_check

    agy, db, ledger = world
    offload_routes._run("S1", False)
    _edit_held(agy)
    out = restore_routes.run_restore(None, AGY_ID, False)
    assert "newer held copy" in out.conversations[0].detail
    assert alerts.current(agy.world.state, alerts.HELD_NEWER)["conversations"] == [AGY_ID]
    firing = [v for v in vault_check.check_vault(agy.world.state) if v.state == "firing"]
    held = [v for v in firing if v.key.startswith(K.KEY_VAULT_HELD_NEWER)]
    assert held and not [v for v in firing if v.key.startswith(K.KEY_VAULT_PURGE_UNVERIFIED)]
    assert "held_newer" in held[0].detail_key and "script" not in held[0].detail_key
    purge.run_purge(agy.world.vault, ledger, holding(agy), now=time.time() + 30 * 86400)
    assert alerts.current(agy.world.state, alerts.HELD_NEWER)["conversations"] == [AGY_ID]
    for path in sorted(holding(agy).rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    ledger.remove(AGY_ID)
    purge.run_purge(agy.world.vault, ledger, holding(agy), now=time.time() + 31 * 86400)
    assert alerts.current(agy.world.state, alerts.HELD_NEWER).get("conversations") == []


def test_the_owner_can_finish_a_newer_held_copy_by_putting_it_in_place_and_restoring_again(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    _edit_held(agy)
    restore_routes.run_restore(None, AGY_ID, False)
    shutil.copyfile(held_db(agy), db)
    out = restore_routes.run_restore(None, AGY_ID, False)
    assert out.conversations[0].status in ("already_present", "written"), out
    assert ledger.get(AGY_ID) is None and not [p for p in holding(agy).rglob("*") if p.is_file()]


def test_a_batch_chosen_by_count_leaves_agy_alone_and_the_card_names_antigravity_when_one_is_named(agy, monkeypatch, tmp_path, lsof):
    _daily_world(agy, monkeypatch, tmp_path)
    assert batch_routes.plan_verdicts(10, 5) == []
    monkeypatch.setattr(C, "AGY_IN_DAILY_RUNS", True)
    planned = batch_routes.plan_verdicts(10, 5)
    assert len(planned) == 1
    text = batch_card.sentence(planned)
    assert "Antigravity's folder" in text and "antigravity" in text


def test_an_lsof_that_cannot_answer_after_the_move_rolls_the_move_back_and_the_asker_says_so(world, lsof, monkeypatch):
    agy, db, ledger = world
    lsof.fail = True
    assert agy_live.open_holders([str(db)]) is None
    lsof.fail = False
    monkeypatch.setattr(agy_live, "open_holders", lambda paths, lsof=None: None)
    before = tree_of(agy.home)
    body = refusal(agy)
    assert body["code"] == C.CODE_IN_USE and tree_of(agy.home) == before and ledger.get(AGY_ID) is None


def test_the_owner_can_drop_a_newer_held_copy_and_a_second_restore_clears_the_row(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    _edit_held(agy)
    restore_routes.run_restore(None, AGY_ID, False)
    assert ledger.get(AGY_ID).state == C.STATE_FAILED
    shutil.copytree(holding(agy), agy.world.state / "aside")
    for path in sorted(holding(agy).rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    restore_routes.run_restore(None, AGY_ID, False)
    assert ledger.get(AGY_ID) is None



def _late_write_in_the_held_log(agy) -> Path:
    wal = Path(str(held_db(agy)) + "-wal")
    wal.write_bytes(b"\x37\x7f\x06\x82" + b"late-message" * 8)
    return wal


def _held_is_kept(agy, ledger) -> None:
    assert held_db(agy).exists() and Path(str(held_db(agy)) + "-wal").stat().st_size > 0
    assert ledger.get(AGY_ID) is not None and ledger.get(AGY_ID).state in (C.STATE_FAILED, C.STATE_CONFLICT)
    assert alerts.current(agy.world.state, alerts.HELD_NEWER)["conversations"] == [AGY_ID]


def test_case_a_a_late_write_in_the_held_log_survives_the_second_offload_and_restore(world, lsof):
    from tests.python.cplugs.save.offload.agy_offload_helpers import age_everything

    agy, db, ledger = world
    offload_routes._run("S1", False)
    due = ledger.get(AGY_ID).offloaded_at + 8 * 86400
    assert purge.run_purge(agy.world.vault, ledger, holding(agy), now=due).purged == [AGY_ID]
    assert [c.status for c in restore_routes.run_restore(None, AGY_ID, False).conversations] == ["written"]
    age_everything(agy)
    offload_routes._run("S1", False)
    _late_write_in_the_held_log(agy)
    out = restore_routes.run_restore(None, AGY_ID, False)
    assert "newer held copy" in out.conversations[0].detail
    _held_is_kept(agy, ledger)


def test_the_runbook_case_with_a_late_write_in_the_held_log_is_kept_too(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    _edit_held(agy)
    restore_routes.run_restore(None, AGY_ID, False)
    shutil.copyfile(held_db(agy), db)
    _late_write_in_the_held_log(agy)
    restore_routes.run_restore(None, AGY_ID, False)
    _held_is_kept(agy, ledger)


def test_the_purge_never_deletes_a_held_database_whose_log_has_bytes(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    _late_write_in_the_held_log(agy)
    result = purge.run_purge(agy.world.vault, ledger, holding(agy), now=ledger.get(AGY_ID).offloaded_at + 8 * 86400)
    assert result.purged == [] and AGY_ID in result.held_newer and held_db(agy).exists()


def test_an_empty_log_and_a_shm_beside_the_held_database_do_not_keep_it(world, lsof):
    agy, db, ledger = world
    Path(str(db) + "-wal").write_bytes(b"")
    Path(str(db) + "-shm").write_bytes(b"\0" * 32768)
    offload_routes._run("S1", False)
    out = restore_routes.run_restore(None, AGY_ID, False)
    assert out.conversations[0].status == "written" and ledger.get(AGY_ID) is None and not [p for p in holding(agy).rglob("*") if p.is_file()]


def test_a_database_that_appears_while_the_brain_files_are_written_is_a_conflict_not_present(world, lsof, monkeypatch):
    from src.plugins.save.vault import restore as vault_restore

    agy, db, ledger = world
    offload_routes._run("S1", False)
    real = vault_restore.write_entry
    done = []

    def writing(blobs, entry, dest):
        real(blobs, entry, dest)
        if not done:
            done.append(1)
            _different_database(db)

    monkeypatch.setattr(vault_restore, "write_entry", writing)
    got = port_module.OffloadRestore().restore_conversation(AGY_ID)
    assert not got.ok and got.status == "conflict", got
    assert held_db(agy).exists() and ledger.get(AGY_ID) is not None
    assert sqlite3.connect(db).execute("select body from steps").fetchone()[0] == "someone else"
    assert not (agy.home / "brain" / AGY_ID).exists()


def test_finishing_a_newer_held_copy_clears_its_alert_and_the_port_names_the_copy_while_it_is_left(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    _edit_held(agy)
    ledger.update(AGY_ID, state=C.STATE_OFFLOADED)
    left = port_module.OffloadRestore().restore_conversation(AGY_ID)
    assert left.ok and "newer held copy" in left.detail
    assert alerts.current(agy.world.state, alerts.HELD_NEWER)["conversations"] == [AGY_ID]
    shutil.copyfile(held_db(agy), db)
    done = restore_routes.run_restore(None, AGY_ID, False)
    assert ledger.get(AGY_ID) is None and not alerts.current(agy.world.state, alerts.HELD_NEWER)["conversations"], done


def test_the_owner_path_needs_every_other_file_of_the_conversation_to_be_on_disk(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    _edit_held(agy)
    restore_routes.run_restore(None, AGY_ID, False)
    shutil.copyfile(held_db(agy), db)
    next((agy.home / "brain" / AGY_ID).rglob("transcript_full.jsonl")).unlink()
    out = restore_routes.run_restore(None, AGY_ID, False)
    assert out.conversations[0].status == "conflict" and held_db(agy).exists() and ledger.get(AGY_ID) is not None


def test_the_runbook_commands_as_written_keep_a_late_row_that_only_the_held_log_has(world, lsof):
    import subprocess

    agy, db, ledger = world
    offload_routes._run("S1", False)
    held = held_db(agy)
    scratch = agy.world.state / "crafted"
    scratch.mkdir()
    conn = sqlite3.connect(scratch / "live.db")
    conn.execute("pragma journal_mode=wal")
    conn.execute("pragma wal_autocheckpoint=0")
    conn.execute("create table steps (n integer, body text)")
    conn.execute("insert into steps values (1, 'old')")
    conn.commit()
    conn.execute("pragma wal_checkpoint(truncate)")
    conn.execute("insert into steps values (99, 'late row')")
    conn.commit()
    for suffix in ("", "-wal"):
        shutil.copyfile(f"{scratch / 'live.db'}{suffix}", f"{held}{suffix}")
    conn.close()
    for stale in (Path(str(held) + "-shm"),):
        stale.unlink(missing_ok=True)
    restore_routes.run_restore(None, AGY_ID, False)
    assert alerts.current(agy.world.state, alerts.HELD_NEWER)["conversations"] == [AGY_ID] and Path(str(held) + "-wal").stat().st_size > 0
    aside = agy.world.state / "aside"
    aside.mkdir()
    for suffix in ("", "-wal", "-shm"):
        if os.path.lexists(f"{db}{suffix}"):
            shutil.move(f"{db}{suffix}", aside / f"{db.name}{suffix}")
    subprocess.run(["sqlite3", str(held), "pragma wal_checkpoint(truncate)"], check=True, capture_output=True)
    seen = subprocess.run(["sqlite3", "-readonly", str(held), "select body from steps where n = 99"], check=True, capture_output=True, text=True).stdout
    assert seen.strip() == "late row"
    shutil.copyfile(held, db)
    out = restore_routes.run_restore(None, AGY_ID, False)
    assert out.conversations[0].status in ("already_present", "written"), out
    assert ledger.get(AGY_ID) is None and not alerts.current(agy.world.state, alerts.HELD_NEWER)["conversations"]
    row = sqlite3.connect(f"file:{db}?immutable=1", uri=True).execute("select body from steps where n = 99").fetchone()
    assert row == ("late row",)
