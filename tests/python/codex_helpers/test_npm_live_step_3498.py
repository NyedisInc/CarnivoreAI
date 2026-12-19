
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Callable, List

import pytest

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import npm_recovery, npm_safety, npm_update, runtime, update
from src.core.codex_helpers.update import BrewRun
from tests.python.codex_helpers.fake_npm import LIBRARY, kill_install, make_npm
from tests.python.codex_helpers.test_npm_3498 import NO_FLAG, READY, _upgrade, _version, npm  # noqa: F401
from tests.python.codex_helpers.test_npm_pending_3498 import backups
from tests.python.codex_helpers.test_npm_safety_3498 import _crash, _recover, db  # noqa: F401


def _repair(npm, runner, starts: Callable[[str], bool] = lambda p: False):
    npm.stage.mkdir(exist_ok=True)
    return npm_update.repair_install(str(npm.link), runner=runner, prober=READY, reader=NO_FLAG, start_prober=starts,
                                     stage_root=str(npm.stage), journal=runtime.journal())



@pytest.mark.parametrize("action", ["repair", "update"])
@pytest.mark.parametrize("by_hand", ["0.176.0", "0.174.0"], ids=["another_version", "same_version_new_files"])
def test_an_install_changed_while_staging_is_left_alone(npm, action, by_hand):
    inner = npm.run

    def runner(argv, timeout, env):
        done = inner(argv, timeout, env)
        if len(argv) > 1 and argv[1] == "install":
            make_npm(npm.prefix, by_hand)
        return done

    npm.stage.mkdir()
    if action == "repair":
        result = _repair(npm, runner)
        assert result.outcome == K.REPAIR_SKIPPED, "nothing was tried, so it does not count against the repair bound"
    else:
        result = update.upgrade(str(npm.link), runner=runner, prober=READY, reader=NO_FLAG, stage_root=str(npm.stage))
        assert result.outcome == update.FAILED
    assert "changed by something else" in result.detail
    assert _version(npm) == by_hand and len(npm.run.installs()) == 1 and backups(npm) == []


def test_no_live_install_starts_while_another_npm_works_on_the_package(npm):
    scope = npm.prefix / "lib/node_modules/@openai"
    (scope / ".codex-AbC123").mkdir()
    result = _upgrade(npm)
    assert result.outcome == update.FAILED and ".codex-AbC123" in result.detail and npm.run.installs() == []



def test_only_the_named_programs_are_started_never_a_library(npm):
    started: List[str] = []

    def starts(path: str) -> bool:
        started.append(Path(path).name)
        return True

    assert _repair(npm, npm.run, starts=starts).outcome == K.REPAIR_SKIPPED
    assert started == ["codex", K.HOST_NAME] and LIBRARY not in started



def test_recovery_leaves_the_journal_while_a_hand_run_npm_works(npm):
    _crash(npm)
    scope = npm.prefix / "lib/node_modules/@openai"
    (scope / "codex").rename(scope / ".codex-AbC123")
    assert _recover(npm) == "busy" and runtime.journal().pending_npm() is not None and not (scope / "codex").exists()
    later = time.time() + K.NPM_SIBLING_SECONDS + 1
    assert update.recover_npm_install(runtime.journal(), runner=npm.run, now=lambda: later) == "restored"


def test_recovery_waits_until_the_install_has_been_quiet_for_some_minutes(npm, monkeypatch):
    monkeypatch.setattr(K, "NPM_QUIET_SECONDS", 300.0)
    _crash(npm)
    kill_install(npm.prefix, "package_gone")
    assert _recover(npm) == "busy"
    assert update.recover_npm_install(runtime.journal(), runner=npm.run, now=lambda: time.time() + 301) == "restored"


def test_a_child_that_started_before_the_lock_was_taken_is_seen_under_the_lock(npm):
    _crash(npm)
    answers = [False, True]
    damage = lambda info: pytest.fail("the install was judged while its npm runs")  # noqa: E731
    assert npm_recovery.recover_pending(runtime.journal(), damage, alive=lambda entry: answers.pop(0)) == "busy"
    assert answers == [] and runtime.journal().pending_npm() is not None



def test_nothing_goes_live_when_the_journal_cannot_be_written(npm, tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    runtime.install(lambda: str(npm.link), lambda _b: None, clock=lambda: 0.0, checker=lambda i, v: None, state_path=locked / "s.json")
    os.chmod(locked, 0o555)
    try:
        result = _upgrade(npm)
    finally:
        os.chmod(locked, 0o755)
    assert result.outcome == update.FAILED and "journal" in result.detail and "nothing was changed" in result.detail
    assert _version(npm) == "0.174.0" and len(npm.run.installs()) == 1 and backups(npm) == []
    assert runtime.journal().pending_npm() is None



def test_a_restore_with_no_backup_answers_false_and_touches_nothing(npm):
    _crash(npm)
    snap = npm_safety.Snapshot.from_entry(runtime.journal().pending_npm())
    shutil.rmtree(snap.backup)
    make_npm(npm.prefix, "0.175.0")
    assert npm_safety.restore(snap, runtime.journal(), damaged=lambda: False) is False
    assert _version(npm) == "0.175.0" and runtime.journal().pending_npm() is not None


@pytest.mark.parametrize("nested", [True, False], ids=["nested", "beside"])
def test_both_layouts_come_back_whole(npm, nested):
    make_npm(npm.prefix, "0.174.0", nested=nested)
    _crash(npm)
    kill_install(npm.prefix, "package_gone")
    assert _recover(npm) == "restored" and _version(npm) == "0.174.0" and backups(npm) == []


def test_a_restored_copy_that_is_damaged_too_is_checked_before_the_set_aside_files_go(npm, db):
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    npm.run.codesign_fails = lambda argv: "broken"
    assert _recover(npm) == "lost" and runtime.journal().pending_npm() is None, "nothing good is left to wait for"
    [backup] = backups(npm)
    [aside] = backup.glob("discarded-package-*")
    assert (aside / "package.json").is_file(), "deleted only after the restored install was checked"
    npm.run.codesign_fails = lambda argv: None
    assert _upgrade(npm).outcome == update.UPDATED
    assert len(backups(npm)) == 1 and (backups(npm)[0] / "package").is_dir(), "set-aside files are no safety copy"


def test_a_restored_install_codesign_cannot_judge_counts_as_restored(npm):
    _crash(npm)
    kill_install(npm.prefix, "package_gone")
    unanswered = lambda a, t, e: BrewRun(-1, "", "", timed_out=True)  # noqa: E731
    assert update.recover_npm_install(runtime.journal(), runner=unanswered) == "restored"
    assert _version(npm) == "0.174.0" and runtime.journal().pending_npm() is None and backups(npm) == []


def test_a_rolled_back_update_codesign_cannot_judge_says_it_was_put_back(npm, db):
    npm.run.die_mid_install = "package_gone"
    inner, live = npm.run, str(npm.prefix / "lib")
    runner = lambda a, t, e: BrewRun(-9, "", "") if a[0] == K.CODESIGN_PATH and a[-1].startswith(live) else inner(a, t, e)  # noqa: E731
    npm.stage.mkdir()
    result = update.upgrade(str(npm.link), runner=runner, prober=READY, reader=NO_FLAG, stage_root=str(npm.stage))
    assert result.outcome == update.FAILED and "put back from the safety copy" in result.detail
    assert runtime.journal().pending_npm() is None
