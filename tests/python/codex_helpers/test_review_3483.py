
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import alerts, constants as K, repair, runtime, update
from src.core.codex_helpers.check import HelperCheck
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.notifications import copy as notify_copy, types
from src.core.notifications.sources import alerts as alert_source
from src.core.notifications.sources import common as _common  # noqa: F401
from src.core.notifications.contracts import NotifyEvent
from tests.python.codex_helpers.test_repair import _cask, _listing, _siblings
from tests.python.codex_helpers.test_repair_runtime import _fake_check
from tests.python.codex_helpers.test_update import Brew, _brew, _outdated_json, _version_of  # noqa: F401

PAGING_KINDS = ("ntfy", "pushover", "pagerduty", "sns", "twilio", "slack")
FRESH_ANSWERS = lambda path: K.FRESH_INFIX in path  # noqa: E731



@pytest.mark.parametrize("prefix", [K.REPAIRED_KEY_PREFIX, K.UPDATE_KEY_PREFIX])
def test_the_info_alerts_have_their_own_type_that_no_destination_gets_by_default(prefix):
    type_id = types.type_for_alert_key(prefix + "0.174.0")
    assert type_id != "alert.self_check"
    assert all(type_id not in types.seed_for_kind(kind) for kind in PAGING_KINDS)
    row = {"id": 1, "key": prefix + "0.174.0", "severity": "info", "params": {"notify_variant": "x", "version": "0.174"}}
    event: NotifyEvent = alert_source.event_for(row)
    assert notify_copy.effective_severity(event) == "info"


def test_the_real_stall_alert_still_pages():
    assert types.type_for_alert_key(K.ALERT_KEY_PREFIX + "0.174.0") == "alert.self_check"
    assert "alert.self_check" in types.seed_for_kind("pagerduty")



@pytest.fixture()
def world(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    db = db_path_for(state)
    service.configure(db, None)
    codex = _cask(tmp_path)
    attempts: List[str] = []
    verdicts: List[str] = [K.HOST_FAILED]

    def repairer(binary: str) -> repair.RepairResult:
        attempts.append(binary)
        return repair.repair_install(binary, prober=FRESH_ANSWERS)

    def arm() -> None:
        runtime.install(lambda: str(codex), lambda _b: "0.174.0", repairer=repairer, state_path=tmp_path / "state" / "repair.json",
                        checker=lambda i, v: _fake_check(i, v, verdicts.pop(0) if len(verdicts) > 1 else verdicts[0]))

    arm()
    yield SimpleNamespace(db=db, codex=codex, attempts=attempts, verdicts=verdicts, arm=arm, tmp=tmp_path)
    runtime.uninstall()
    service.configure(None, None)



def test_the_guard_keeps_the_last_repair_outcome_on_later_checks(world):
    first = runtime.check_now()
    again = runtime.check_now(force=True)
    assert first.repair.outcome == K.REPAIR_FAILED and len(world.attempts) == 1
    assert again.repair is not None and again.repair.step == first.repair.step


def test_the_guard_survives_a_restart(world):
    runtime.check_now()
    runtime.uninstall()
    world.arm()
    after = runtime.check_now()
    assert len(world.attempts) == 1, "a restart must not retry the repair"
    assert after.repair is not None and after.repair.outcome == K.REPAIR_FAILED


def test_an_original_that_answers_is_not_repaired(tmp_path):
    codex = _cask(tmp_path)
    before, inode = _listing(codex.parent), codex.parent.stat().st_ino
    result = repair.repair_install(str(codex), prober=lambda path: True)
    assert (result.outcome, result.step) == (K.REPAIR_SKIPPED, K.STEP_ORIGINAL_ANSWERS)
    assert codex.parent.stat().st_ino == inode and _listing(codex.parent) == before and _siblings(codex) == ["bin"]


def test_a_failed_recheck_leaves_no_copy_behind(world):
    check = runtime.check_now()
    assert check.repair.step == K.STEP_RECHECK and check.repair.restored is True
    assert not any(K.FAILED_INFIX in n for n in _siblings(world.codex))



@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS")
def test_the_swap_never_leaves_bin_missing(tmp_path, monkeypatch):
    codex = _cask(tmp_path)
    folder = codex.parent
    seen: List[bool] = []
    real = os.rename

    def spying(src, dst, *a, **kw):
        seen.append(folder.exists())
        return real(src, dst, *a, **kw)

    monkeypatch.setattr(repair.os, "rename", spying)
    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS)
    assert result.outcome == K.REPAIR_REPAIRED and seen and all(seen), "bin was missing during a rename"


def test_a_second_rename_that_fails_restores_the_original(tmp_path, monkeypatch):
    codex = _cask(tmp_path)
    before, inode = _listing(codex.parent), codex.parent.stat().st_ino
    monkeypatch.setattr(repair, "_exchange", lambda a, b: False)
    real = os.rename
    calls: List[tuple] = []

    def flaky(src, dst, *a, **kw):
        calls.append((str(src), str(dst)))
        if K.FRESH_INFIX in str(src) and str(dst) == str(codex.parent):
            raise OSError("disk says no")
        return real(src, dst, *a, **kw)

    monkeypatch.setattr(repair.os, "rename", flaky)
    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS)
    assert (result.outcome, result.step) == (K.REPAIR_FAILED, K.STEP_SWAP)
    assert codex.parent.stat().st_ino == inode and _listing(codex.parent) == before


def test_boot_recovery_puts_the_only_stuck_folder_back(tmp_path):
    codex = _cask(tmp_path)
    folder = codex.parent
    folder.rename(folder.with_name("bin.stuck-20261204-101010"))
    assert repair.recover(folder) is True and (folder / "codex").is_file()


def test_boot_recovery_leaves_doubt_alone(tmp_path):
    codex = _cask(tmp_path)
    folder = codex.parent
    folder.rename(folder.with_name("bin.stuck-20261204-101010"))
    (folder.parent / "bin.stuck-20261204-111111").mkdir()
    assert repair.recover(folder) is False and not folder.exists()
    (folder.parent / "bin.stuck-20261204-111111").rmdir()
    (folder.parent / "bin.stuck-20261204-101010").rename(folder)
    assert repair.recover(folder) is False


def test_an_interrupted_swap_is_recovered_when_the_check_arms(world):
    folder = world.codex.parent
    stuck = folder.with_name("bin.stuck-20261204-101010")
    runtime.uninstall()
    from src.core.codex_helpers import repair_state

    repair_state.RepairState(world.tmp / "state" / "repair.json").begin_swap(str(folder), str(stuck))
    folder.rename(stuck)
    world.arm()
    assert (folder / "codex").is_file()


def _stamp_ago(seconds: float) -> str:
    return (datetime.now() - timedelta(seconds=seconds)).strftime(K.STAMP_FORMAT)


def test_an_old_orphaned_fresh_copy_is_cleaned_and_a_young_one_kept(world):
    old = world.codex.parent.with_name("bin" + K.FRESH_INFIX + _stamp_ago(K.REPAIR_TOTAL_SECONDS * 3))
    young = world.codex.parent.with_name("bin" + K.FRESH_INFIX + _stamp_ago(1))
    for p in (old, young):
        p.mkdir()
    world.verdicts[:] = [K.OK]
    runtime.check_now()
    assert not old.exists() and young.exists()


def test_a_real_copytree_of_an_old_folder_does_not_look_old(world):
    folder = world.codex.parent
    long_ago = time.time() - 86400 * 30
    os.utime(folder, (long_ago, long_ago))
    fresh = folder.with_name("bin" + K.FRESH_INFIX + _stamp_ago(1))
    shutil.copytree(folder, fresh, symlinks=True, copy_function=shutil.copy2)
    assert fresh.stat().st_mtime < time.time() - 86400, "premise: copytree carries the old mtime over"
    world.verdicts[:] = [K.OK]
    runtime.check_now()
    assert fresh.exists(), "another server's copy in progress was deleted because its mtime is old"


def test_a_fresh_folder_a_journal_entry_names_is_never_cleaned(world):
    folder = world.codex.parent
    stamp = _stamp_ago(K.REPAIR_TOTAL_SECONDS * 3)
    fresh = folder.with_name("bin" + K.FRESH_INFIX + stamp)
    fresh.mkdir()
    runtime._state.begin_swap(str(folder), str(folder.with_name("bin" + K.STUCK_INFIX + stamp)))  # noqa: SLF001
    world.verdicts[:] = [K.OK]
    runtime.check_now()
    assert fresh.exists()


def _hold_lock(folder: Path) -> subprocess.Popen:
    code = ("import fcntl, sys\nf = open(sys.argv[1], 'a+')\nfcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "print('held', flush=True)\nsys.stdin.read()\n")
    proc = subprocess.Popen([sys.executable, "-c", code, str(folder.parent / K.REPAIR_LOCK_FILE)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc


def test_a_second_process_holding_the_lock_makes_cleanup_and_repair_skip(world):
    folder = world.codex.parent
    old = folder.with_name("bin" + K.FRESH_INFIX + _stamp_ago(K.REPAIR_TOTAL_SECONDS * 3))
    old.mkdir()
    holder = _hold_lock(folder)
    try:
        check = runtime.check_now()
        assert world.attempts == [] and old.exists() and check.repair is None
    finally:
        holder.stdin.close()
        holder.wait(timeout=10)
    again = runtime.check_now(force=True)
    assert len(world.attempts) == 1 and not old.exists() and again.repair is not None


def test_a_restore_that_cannot_rename_reports_false_and_never_raises(tmp_path, monkeypatch):
    codex = _cask(tmp_path)
    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS)

    def boom(*a, **kw):
        raise OSError("no")

    monkeypatch.setattr(repair, "_exchange", lambda a, b: False)
    monkeypatch.setattr(repair.os, "rename", boom)
    assert repair.restore(result) is False


def test_the_alert_does_not_claim_the_original_is_back_when_the_restore_failed():
    check = HelperCheck(identity=("/x/Caskroom/codex/0.174.0/bin/codex", 1, 1), binary="/x/Caskroom/codex/0.174.0/bin/codex",
                        version="0.174.0", verdict=K.HOST_FAILED,
                        repair=repair.RepairResult(K.REPAIR_FAILED, step=K.STEP_RECHECK, folder="/x/Caskroom/codex/0.174.0/bin",
                                                   kept_at="/x/Caskroom/codex/0.174.0/bin.stuck-1", restored=False))
    key = alerts.detail_key_for(check)
    assert key == K.RESTORE_FAILED_DETAIL_KEY
    from src.core.notifications.catalog_lines import read_prefixed

    text = read_prefixed(("app_alert.self_check.codex_helpers.host_failed.",))[key]
    assert "{kept_at}" in text and "back in place" not in text and "rename" in text



def test_a_brew_timeout_sends_sigterm_before_sigkill(tmp_path, monkeypatch):
    marker, ready = tmp_path / "termed", tmp_path / "ready"
    script, body = tmp_path / "slow", tmp_path / "slow.py"
    script.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(body))}\n")
    body.write_text(f"import signal, sys, time\n"
                      f"def term(*a):\n    open({str(marker)!r}, 'w').write('x')\n    sys.exit(0)\n"
                      f"signal.signal(signal.SIGTERM, term)\nopen({str(ready)!r}, 'w').write('x')\ntime.sleep(600)\n")
    script.chmod(0o755)
    monkeypatch.setattr(K, "BREW_TERM_GRACE_SECONDS", 5.0)
    started = time.monotonic()
    run = update._default_runner([str(script)], 3.0, {"PATH": "/usr/bin:/bin"})  # noqa: SLF001
    assert run.timed_out and ready.exists() and marker.exists(), "brew got SIGKILL with no chance to stop cleanly"
    assert time.monotonic() - started < 15


def test_a_timed_out_upgrade_names_the_check_and_does_not_say_nothing_changed(world):
    brew = Brew(world.tmp, update.BrewRun(0, _outdated_json(), ""), update.BrewRun(-1, "", "", timed_out=True))
    (world.tmp / "bin").mkdir(exist_ok=True)
    (world.tmp / "bin" / "brew").write_text("#!/bin/sh\n")
    link = world.tmp / "bin" / "codex"
    if not link.exists():
        link.symlink_to(world.codex)
    result = update.upgrade(str(link), runner=brew)
    assert result.outcome == update.FAILED and "codex_helpers_check" in result.detail and "nothing was changed" not in result.detail
    from src.core.notifications.catalog_lines import read_prefixed

    assert "nothing was changed" not in read_prefixed(("app_alert.codex_update.",))["app_alert.codex_update.failed"]



def test_the_button_text_says_to_restart_open_sessions():
    from src.core.notifications.catalog_lines import read_prefixed

    lines = read_prefixed(("app_alert.action.update_codex", "app_alert.self_check.codex_update.detail"))
    for key in ("app_alert.action.update_codex.done", "app_alert.self_check.codex_update.detail"):
        assert "restart" in lines[key] and "helpers may fail" in lines[key]
    assert update.UpgradeResult(update.UPDATED, restart_open_sessions=True).to_dict()["restart_open_sessions"] is True


def _linked(tmp: Path, version: str) -> Path:
    folder = tmp / K.CASK_ROOT_DIR / K.CASK_NAME / version / K.CASK_BIN_DIR
    folder.mkdir(parents=True, exist_ok=True)
    for name in K.HELPER_NAMES:
        (folder / name).write_text("#!/bin/sh\n")
    (tmp / "bin").mkdir(exist_ok=True)
    (tmp / "bin" / "brew").write_text("#!/bin/sh\n")
    link = tmp / "bin" / "codex"
    if link.is_symlink():
        link.unlink()
    link.symlink_to(folder / "codex")
    return link


def test_an_upgrade_done_outside_carnivore_shows_at_once(tmp_path):
    update.reset()
    link = _linked(tmp_path, "0.173.0")
    brew = Brew(tmp_path, update.BrewRun(0, _outdated_json("0.173.0", "0.174.0"), ""), update.BrewRun(0, "", ""))
    assert update.status(str(link), runner=brew).installed == "0.173.0"
    _linked(tmp_path, "0.174.0")
    brew.outdated = update.BrewRun(0, json_empty(), "")
    again = update.status(str(link), runner=brew)
    assert again.installed == "0.174.0" and again.update_available is False and len(brew.calls) == 2


def json_empty() -> str:
    return '{"formulae": [], "casks": []}'


def test_only_the_newest_update_alert_stays_open(world):
    link = _linked(world.tmp, "0.173.0")
    update.reset()
    first = Brew(world.tmp, update.BrewRun(0, _outdated_json("0.173.0", "0.174.0"), ""), update.BrewRun(0, "", ""))
    update.refresh_notice(runner=first)
    update.reset()
    second = Brew(world.tmp, update.BrewRun(0, _outdated_json("0.173.0", "0.175.0"), ""), update.BrewRun(0, "", ""))
    update.refresh_notice(runner=second)
    keys = lambda: sorted(a["key"] for a in service.list_view(world.db, include_closed=False, limit=50)["alerts"]  # noqa: E731
                          if a["key"].startswith(K.UPDATE_KEY_PREFIX))
    assert keys() == [K.UPDATE_KEY_PREFIX + "0.175.0"]
    update.reset()
    update.refresh_notice(runner=Brew(world.tmp, update.BrewRun(0, json_empty(), ""), update.BrewRun(0, "", "")))
    assert keys() == []
