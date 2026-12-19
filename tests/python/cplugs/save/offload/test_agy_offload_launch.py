
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from src.core.agy import launch as agy_launch
from src.core.backup_health import offload_guard, offloaded_marker
from src.core.respawn import transcript_guard
from src.core.session_respawn import RESPAWN_OFFLOADED, RESPAWN_REPLAY, RespawnPlan
from src.core.session_transcript_presence import CONVERSATION_ABSENT, CONVERSATION_UNCHECKED, family_conversation_presence
from src.plugins.save import offload_restore_port as port_module
from src.plugins.save.offload import offload_routes
from src.plugins.sdk import offload_restore as sdk_port
from tests.python.cplugs.save.agy_helpers import AGY_ID, LOGS, agy  # noqa: F401
from tests.python.cplugs.save.offload.agy_offload_helpers import closed_conversation, install, lsof, tree_of  # noqa: F401
from tests.python.cplugs.save.offload.test_agy_offload import world  # noqa: F401


class _Profile:

    id = "whatever-name"
    agent = {"process": "agy", "rules": "agy"}


def _run_guard(tmp_path: Path, home: Path) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "agy"
    fake.write_text(f"#!/bin/sh\necho started > {tmp_path}/agy-ran\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    command = agy_launch.wrap_command(_Profile(), f"agy --conversation {AGY_ID}", None)
    env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin"}
    return subprocess.run(["sh", "-c", command], capture_output=True, text=True, env=env, timeout=20, check=False)


def test_the_launch_string_never_starts_agy_on_a_conversation_whose_database_is_missing(tmp_path):
    home = tmp_path / "home"
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    missing = _run_guard(tmp_path, home)
    assert missing.returncode == 1 and "offloaded" in missing.stderr and not (tmp_path / "agy-ran").exists()
    store = home / ".gemini" / "antigravity-cli"
    (store / "conversations").mkdir()
    (store / "conversations" / f"{AGY_ID}.db").write_bytes(b"x")
    dbonly = _run_guard(tmp_path, home)
    assert dbonly.returncode == 0 and (tmp_path / "agy-ran").exists()


def test_a_launch_that_resumes_nothing_gets_no_guard_and_another_profile_is_untouched():
    assert agy_launch.resume_guard("agy") == "" and agy_launch.wrap_command(object(), "claude --resume " + AGY_ID, None) == "claude --resume " + AGY_ID
    assert agy_launch.wrap_command(_Profile(), "agy", None) == "export AGY_CLI_OSC7501=on; agy"


def test_the_launch_guard_names_an_agy_resume_and_the_presence_check_measures_an_offloaded_one(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    offloaded_marker.write(state, [(AGY_ID, ["S1"], 1000)], {AGY_ID: 1.0})
    monkeypatch.setattr(offload_guard, "_state_dir", lambda: state)
    assert offload_guard.resumed_offloaded(["--conversation", AGY_ID]).conversation_id == AGY_ID
    assert offload_guard.resumed_offloaded(["--conversation", "08b90c11-a1f0-4a67-bfd0-73c99ec89157"]) is None
    from src.config import settings

    monkeypatch.setattr(settings, "state_dir_override", str(state))
    home = tmp_path / "agy-home"
    (home / "brain").mkdir(parents=True)
    assert family_conversation_presence("custom", AGY_ID, agy_home=str(home)).outcome == CONVERSATION_ABSENT
    assert family_conversation_presence("custom", "08b90c11-a1f0-4a67-bfd0-73c99ec89157", agy_home=str(home)).outcome == CONVERSATION_UNCHECKED
    plan = transcript_guard.refuse_if_transcript_missing(RespawnPlan(kind=RESPAWN_REPLAY, resume_uuid=AGY_ID), CONVERSATION_ABSENT)
    assert plan.kind == RESPAWN_OFFLOADED


def test_the_restore_port_core_calls_before_a_wake_brings_an_agy_conversation_back_whole(world, lsof, monkeypatch):
    agy, db, ledger = world
    before = tree_of(agy.home)
    offload_routes._run("S1", False)
    assert not db.exists()
    port = port_module.OffloadRestore()
    got = port.restore_conversation(AGY_ID)
    assert got.ok and got.status == "written" and tree_of(agy.home) == before
    assert ledger.get(AGY_ID) is None


def test_a_restore_that_cannot_run_answers_false_with_a_reason_so_the_launch_is_refused(world, lsof):
    agy, db, ledger = world
    offload_routes._run("S1", False)
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"not a sqlite database" * 50)
    got = port_module.OffloadRestore().restore_conversation(AGY_ID)
    assert not got.ok and got.detail
    assert not (agy.home / "brain" / AGY_ID).exists()
    assert ledger.get(AGY_ID) is not None
