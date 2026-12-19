
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import List

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import alerts, npm_recovery, npm_safety, repair, runtime, update
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.check import HelperCheck
from src.core.codex_helpers.update import BrewRun
from tests.python.codex_helpers.fake_npm import kill_install
from tests.python.codex_helpers.test_launch_and_alerts_3498 import FLAGGED, _arm, _keys
from tests.python.codex_helpers.test_npm_3498 import NO_FLAG, READY, _upgrade, _version, npm  # noqa: F401
from tests.python.codex_helpers.test_npm_pending_3498 import _host, _repair, backups
from tests.python.codex_helpers.test_npm_safety_3498 import _crash, _recover, db  # noqa: F401

FAILED_KEY = K.NPM_RESTORE_KEY_PREFIX + "codex"
WAITING_KEY = K.NPM_RESTORE_KEY_PREFIX + "waiting"
STUCK_KEY = K.NPM_RESTORE_KEY_PREFIX + "stuck"


def _package(npm) -> Path:
    return npm.prefix / "lib/node_modules/@openai/codex"


def _recover_at(npm, at: float):
    return update.recover_npm_install(runtime.journal(), runner=npm.run, now=lambda: at)


def _child(started: str) -> None:
    journal = runtime.journal()
    journal.begin_npm({**journal.pending_npm(), "child_pid": str(os.getpid()), "child_started": started})



@pytest.mark.parametrize("copy", ["missing", "damaged"])
@pytest.mark.parametrize("live", ["host_gone", "package_json_gone"])
def test_an_update_installs_afresh_when_no_good_copy_is_left(npm, db, copy, live):
    _crash(npm)
    [backup] = backups(npm)
    for package in [_package(npm)] + ([backup / "package"] if copy == "damaged" else []):
        next(package.rglob(K.HOST_NAME)).unlink() if live == "host_gone" else (package / "package.json").unlink()
    if copy == "missing":
        shutil.rmtree(backup)
    assert _recover(npm) == "lost" and runtime.journal().pending_npm() is None
    assert _keys(db) == [FAILED_KEY], "codex is still broken, and the alert carries the command"
    npm.run.view = "0.174.0"
    result = _upgrade(npm)
    assert result.outcome == update.UPDATED and result.restart_open_sessions and _version(npm) == "0.174.0"
    assert _host(npm).is_file() and _keys(db) == []


def test_a_repair_installs_afresh_when_no_good_copy_is_left(npm, db):
    _crash(npm)
    shutil.rmtree(backups(npm)[0])
    _host(npm).unlink()
    assert _repair(npm).outcome == K.REPAIR_REPAIRED and _host(npm).is_file() and runtime.journal().pending_npm() is None


def test_a_restore_that_only_hit_an_error_is_tried_again(npm, db, monkeypatch):
    _crash(npm)
    _host(npm).unlink()
    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", lambda *_a: (_ for _ in ()).throw(OSError("disk went away")))
        assert _recover(npm) == "failed" and runtime.journal().pending_npm() is not None
    assert _recover(npm) == "restored"



def test_a_leftover_folder_does_not_hold_recovery_once_the_recorded_npm_is_gone(npm, monkeypatch):
    monkeypatch.setattr(K, "NPM_QUIET_SECONDS", 300.0)
    _crash(npm)
    _child("another process had this pid")
    _package(npm).rename(_package(npm).parent / ".codex-AbC123")
    assert _recover_at(npm, time.time()) == "busy", "the quiet rule still holds"
    assert _recover_at(npm, time.time() + 301) == "restored"


def test_a_leftover_folder_still_holds_recovery_when_no_npm_child_was_recorded(npm):
    _crash(npm)
    _package(npm).rename(_package(npm).parent / ".codex-AbC123")
    assert _recover_at(npm, time.time() + 301) == "busy"


def test_a_crash_is_told_once_while_recovery_waits_and_the_alert_ends_when_codex_is_back(npm, db, monkeypatch):
    monkeypatch.setattr(K, "NPM_QUIET_SECONDS", 300.0)
    _crash(npm)
    _child("another process had this pid")
    assert _recover(npm) == "busy" and _keys(db) == [], "the live install is whole, so there is nothing to tell"
    kill_install(npm.prefix, "package_gone")
    assert [_recover(npm), _recover(npm)] == ["busy", "busy"] and _keys(db) == [WAITING_KEY]
    assert _recover_at(npm, time.time() + 301) == "restored" and _keys(db) == []


def test_the_waiting_alert_gives_way_to_the_one_with_the_command(npm, db, monkeypatch):
    _crash(npm)
    _host(npm).unlink()
    monkeypatch.setattr(K, "NPM_QUIET_SECONDS", 300.0)
    assert _recover(npm) == "busy" and _keys(db) == [WAITING_KEY]
    shutil.rmtree(backups(npm)[0])
    assert _recover_at(npm, time.time() + 301) == "lost" and _keys(db) == [FAILED_KEY]



@pytest.mark.parametrize("action", ["update", "repair"])
def test_nothing_is_staged_beside_a_leftover_folder_and_no_other_npm_is_blamed(npm, action):
    (_package(npm).parent / ".codex-AbC123").mkdir()
    result = _upgrade(npm) if action == "update" else _repair(npm)
    assert result.outcome == (update.FAILED if action == "update" else K.REPAIR_SKIPPED)
    assert npm.run.installs() == [] and ".codex-AbC123" in result.detail and "another npm" not in result.detail


def test_a_folder_that_appears_while_staging_still_stops_the_live_step(npm):
    inner = npm.run

    def runner(argv, timeout, env):
        if len(argv) > 1 and argv[1] == "install":
            (_package(npm).parent / ".codex-AbC123").mkdir()
        return inner(argv, timeout, env)

    npm.stage.mkdir()
    result = update.upgrade(str(npm.link), runner=runner, prober=READY, reader=NO_FLAG, stage_root=str(npm.stage))
    assert result.outcome == update.FAILED and len(npm.run.installs()) == 1 and _version(npm) == "0.174.0"



def _copy(npm, stamp: str, *, part: str = "package") -> Path:
    folder = npm.prefix / "lib" / f"{K.BACKUP_PREFIX}{stamp}"
    (folder / part).mkdir(parents=True)
    return folder


def test_the_unknown_limit_keeps_the_newest_two_copies(npm):
    old = [_copy(npm, f"2026010{day}-000000Z") for day in (1, 2, 3)]
    _crash(npm)
    unanswered = lambda a, t, e: BrewRun(-1, "", "", timed_out=True)  # noqa: E731
    at = time.time()
    for n in range(K.RECOVERY_UNKNOWN_PASSES):
        assert len(backups(npm)) == 4, "nothing is removed while the journal is pending"
        update.recover_npm_install(runtime.journal(), runner=unanswered, now=lambda n=n: at + n * K.RECOVERY_UNKNOWN_GAP_SECONDS)
    assert runtime.journal().pending_npm() is None
    assert len(backups(npm)) == 2 and backups(npm)[0] == old[-1] and any(backups(npm)[1].rglob(K.HOST_NAME))


def test_a_copy_a_pending_journal_points_to_is_never_pruned(npm):
    _crash(npm)
    [pending] = backups(npm)
    newer = [_copy(npm, f"2099010{day}-000000Z") for day in (1, 2, 3)]
    aside = _copy(npm, "20990104-000000Z", part="discarded-package-1")
    npm_safety.prune(npm.prefix / "lib", runtime.journal(), keep=2)
    assert backups(npm) == [pending, *newer[1:]] and not aside.exists(), "a folder of set-aside files is no safety copy"



def test_not_applicable_closes_only_the_alerts_of_other_versions(npm, db):
    verdicts = [K.BLOCKED]
    _arm(npm, verdicts, helpers=FLAGGED)
    runtime.check_now()
    alerts.raise_npm_restore_failed("0.174.0", "npm ...")
    mine = _keys(db)
    assert K.ALERT_KEY_PREFIX + "0.174.0" in mine and FAILED_KEY in mine
    for prefix in (K.ALERT_KEY_PREFIX, K.APPROVAL_KEY_PREFIX):
        service.raise_alert(prefix + "0.173.0", source=K.ALERT_SOURCE, severity="error", title_key=K.APPROVAL_TITLE_KEY)
    verdicts[0] = K.NOT_APPLICABLE
    runtime.check_now(force=True)
    runtime.check_now()
    assert _keys(db) == mine
    verdicts[0] = K.OK
    runtime.check_now(force=True)
    assert _keys(db) == [K.APPROVAL_KEY_PREFIX + "0.174.0"], "the helpers answer, and one still waits for its approval"


def test_an_approval_alert_stays_when_the_check_measured_nothing(npm, db):
    helpers = list(FLAGGED)
    verdicts = [K.OK]
    runtime.install(lambda: str(npm.link), lambda _b: None, clock=lambda: 0.0,
                    checker=lambda i, v: HelperCheck(identity=i, binary=i[0], version=v, verdict=verdicts[0], helpers=list(helpers)))
    runtime.check_now()
    before = _keys(db)
    assert before == [K.APPROVAL_KEY_PREFIX + "0.174.0"]
    helpers.clear()
    verdicts[0] = K.NOT_APPLICABLE
    runtime.check_now(force=True)
    assert _keys(db) == before
    verdicts[0] = K.OK
    runtime.check_now(force=True)
    assert _keys(db) == []



def test_an_orphaned_npm_that_still_runs_after_an_hour_is_told(npm, db):
    _crash(npm)
    _child(npm_recovery.process_start(os.getpid()))
    assert _recover_at(npm, time.time() + 1800) == "busy" and _keys(db) == []
    assert _recover_at(npm, time.time() + K.RECOVERY_STUCK_SECONDS + 1) == "busy" and _keys(db) == [STUCK_KEY]
    [alert] = service.list_view(db, include_closed=False, limit=5)["alerts"]
    assert str(os.getpid()) in alert["params"]["pid"]
    _child("another process had this pid")
    assert _recover(npm) == "finished" and _keys(db) == []


def test_the_alert_says_the_repair_failed_after_one_that_was_only_put_off(npm, db):
    results = [repair.RepairResult(K.REPAIR_SKIPPED, step=K.STEP_CHANGED), repair.RepairResult(K.REPAIR_FAILED, step=K.STEP_COPY)]
    _arm(npm, [K.HOST_FAILED], lambda b: results.pop(0))
    runtime.check_now()
    runtime.check_now()
    [alert] = service.list_view(db, include_closed=False, limit=5)["alerts"]
    assert alert["params"]["step"] == K.STEP_COPY and alert["detail_key"] == K.NPM_FAILED_DETAIL_KEY
    seen = alert["count"]
    runtime.check_now()
    assert service.list_view(db, include_closed=False, limit=5)["alerts"][0]["count"] == seen


@pytest.mark.parametrize("by", ["recovery", "update"])
def test_a_restore_drops_the_cached_checks(npm, db, by):
    measured: List[str] = []
    runtime.install(lambda: str(npm.link), lambda _b: None, clock=lambda: 0.0,
                    checker=lambda i, v: measured.append(v) or HelperCheck(identity=i, binary=i[0], version=v, verdict=K.OK, helpers=[]))
    runtime.check_now()
    runtime.check_now()
    assert measured == ["0.174.0"], "cached"
    if by == "recovery":
        _crash(npm)
        next(_package(npm).rglob(K.HOST_NAME)).unlink()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(update, "_default_runner", npm.run)
            runtime.check_now()
    else:
        npm.run.die_mid_install = "package_gone"
        assert _upgrade(npm).outcome == update.FAILED
        runtime.check_now()
    assert _version(npm) == "0.174.0" and measured == ["0.174.0", "0.174.0"], "the files that are back were measured again"
