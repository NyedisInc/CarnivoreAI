
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest
import structlog

from src.core.app_alerts import service
from src.core.codex_helpers import constants as K
from src.core.codex_helpers import probe_child, repair, repair_policy, runtime, stuck_prune, update
from src.core.codex_helpers.repair_state import RepairState
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.notifications.catalog_lines import read_prefixed
from tests.python.codex_helpers import fakes
from tests.python.codex_helpers.test_repair import _cask, _siblings
from tests.python.codex_helpers.test_repair_runtime import _alerts, _fake_check
from tests.python.codex_helpers.test_update import _brew, _outdated_json, world as update_world  # noqa: F401

START = 1_800_000_000.0
MIN = 60.0
HOUR = 3600.0


@pytest.fixture()
def clocked(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    db = db_path_for(state)
    service.configure(db, None)
    codex = _cask(tmp_path)
    now = [START]
    verdicts: List[str] = []
    attempts: List[str] = []
    fresh_answers = [True]

    def repairer(binary: str) -> repair.RepairResult:
        attempts.append(binary)
        return repair.repair_install(binary, prober=lambda path: K.FRESH_INFIX in path and fresh_answers[0],
                                     clock=lambda: datetime.fromtimestamp(now[0]))

    def checker(identity, version):
        return _fake_check(identity, version, verdicts.pop(0) if len(verdicts) > 1 else verdicts[0])

    def arm(path=state / K.REPAIR_STATE_FILE) -> None:
        runtime.install(lambda: str(codex), lambda _b: "0.174.0", checker=checker, repairer=repairer,
                        state_path=path, clock=lambda: now[0])

    arm()
    yield SimpleNamespace(db=db, codex=codex, now=now, verdicts=verdicts, attempts=attempts, arm=arm,
                          state=state / K.REPAIR_STATE_FILE, fresh_answers=fresh_answers)
    runtime.uninstall()
    service.configure(None, None)


def _advance(w, seconds: float) -> None:
    w.now[0] += seconds



def test_a_host_that_froze_again_after_a_good_repair_is_repaired_again(clocked):
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK, K.HOST_FAILED, K.OK]
    runtime.check_now()
    _advance(clocked, 31 * MIN)
    check = runtime.check_now()
    assert len(clocked.attempts) == 2 and check.verdict == K.OK
    assert check.repair.did_not_hold is True
    [note] = _alerts(clocked, K.REPAIRED_KEY_PREFIX)
    assert note["detail_key"] == K.REPAIRED_AGAIN_DETAIL_KEY


def test_two_repairs_inside_the_gap_are_refused_and_the_alert_says_it_did_not_hold(clocked):
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK, K.HOST_FAILED]
    runtime.check_now()
    _advance(clocked, 10 * MIN)
    check = runtime.check_now()
    assert len(clocked.attempts) == 1 and check.verdict == K.HOST_FAILED and check.repair.did_not_hold is True
    [alert] = _alerts(clocked, K.ALERT_KEY_PREFIX)
    assert alert["detail_key"] == K.DID_NOT_HOLD_DETAIL_KEY


def test_at_most_three_repairs_in_24_hours_and_none_after_three_in_a_row_did_not_hold(clocked):
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK] * 3 + [K.HOST_FAILED]
    for _ in range(3):
        runtime.check_now()
        _advance(clocked, 31 * MIN)
    runtime.check_now()
    assert len(clocked.attempts) == 3, "the fourth inside 24 hours is refused"
    _advance(clocked, 25 * HOUR)
    runtime.check_now()
    assert len(clocked.attempts) == 3, "three in a row did not hold: this version is given up on, window or not"


def test_a_failed_repair_is_not_repeated_for_24_hours(clocked):
    clocked.verdicts[:] = [K.HOST_FAILED]
    clocked.fresh_answers[0] = False
    check = runtime.check_now()
    assert (check.repair.outcome, check.repair.step) == (K.REPAIR_FAILED, K.STEP_PROBE)
    _advance(clocked, 2 * HOUR)
    runtime.check_now(force=True)
    assert len(clocked.attempts) == 1
    _advance(clocked, 23 * HOUR)
    runtime.check_now(force=True)
    assert len(clocked.attempts) == 2


def test_the_history_survives_a_restart_and_an_old_state_file_still_loads(clocked, tmp_path):
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK, K.HOST_FAILED]
    runtime.check_now()
    runtime.uninstall()
    clocked.arm()
    _advance(clocked, 10 * MIN)
    check = runtime.check_now()
    assert len(clocked.attempts) == 1 and check.repair.did_not_hold is True
    old = tmp_path / "old.json"
    key = "/c/bin|0.174.0"
    old.write_text(json.dumps({"results": {key: {"outcome": "repaired", "folder": "/c/bin"}}, "swap": {}}))
    loaded = RepairState(old, clock=lambda: START)
    assert loaded.result(key)["outcome"] == "repaired" and loaded.attempts(key) == [{"at": 0.0, "outcome": "repaired"}]
    assert repair_policy.decide(loaded.attempts(key), START).allowed is True


def test_the_policy_is_pure_and_bounded():
    t = START
    one = [{"at": t - 40 * MIN, "outcome": "repaired"}]
    assert repair_policy.decide(one, t) == repair_policy.Decision(True, repair_policy.REASON_ALLOWED, True)
    assert repair_policy.decide(one, t - 20 * MIN).reason == repair_policy.REASON_TOO_SOON
    assert repair_policy.decide([{"at": t - HOUR, "outcome": "failed"}], t).reason == repair_policy.REASON_FAILED_RECENTLY
    three = [{"at": t - (i + 1) * HOUR, "outcome": "repaired"} for i in range(3)]
    assert repair_policy.decide(three, t).reason == repair_policy.REASON_CAP



def test_the_alert_tells_the_owner_to_update_when_a_newer_codex_is_known(clocked, monkeypatch):
    monkeypatch.setattr(update, "cached_latest", lambda _binary, key=None: "0.175.0")
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK, K.HOST_FAILED]
    runtime.check_now()
    _advance(clocked, 10 * MIN)
    runtime.check_now()
    [alert] = _alerts(clocked, K.ALERT_KEY_PREFIX)
    assert alert["detail_key"] == K.DID_NOT_HOLD_UPDATE_DETAIL_KEY and alert["params"]["latest"] == "0.175.0"


def test_the_new_alert_words_are_plain_lowercase_and_name_the_problem_and_the_fix():
    lines = read_prefixed(("app_alert.self_check.codex_helpers.",))
    for key in (K.DID_NOT_HOLD_DETAIL_KEY, K.DID_NOT_HOLD_UPDATE_DETAIL_KEY, K.REPAIRED_AGAIN_DETAIL_KEY):
        text = lines[key]
        assert text == text.lower() and not re.search("[–—]", text)
    for key in (K.DID_NOT_HOLD_DETAIL_KEY, K.DID_NOT_HOLD_UPDATE_DETAIL_KEY):
        for phrase in ("timing out", "did not hold", "{update_command}"):
            assert phrase in lines[key]
    assert "{latest}" in lines[K.DID_NOT_HOLD_UPDATE_DETAIL_KEY] and "{update_command}" in lines[K.DID_NOT_HOLD_UPDATE_DETAIL_KEY]


def test_the_stall_alert_is_refreshed_with_the_update_advice_once_brew_finds_a_newer_codex(clocked):
    prefix = clocked.codex.parents[4]
    (prefix / "bin").mkdir()
    (prefix / "bin" / "brew").write_text("#!/bin/sh\n")
    update.reset()
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK, K.HOST_FAILED]
    runtime.check_now()
    _advance(clocked, 10 * MIN)
    runtime.check_now()
    [before] = _alerts(clocked, K.ALERT_KEY_PREFIX)
    assert before["detail_key"] == K.DID_NOT_HOLD_DETAIL_KEY
    update.refresh_notice(runner=lambda *_a: update.BrewRun(1, _outdated_json("0.174.0", "0.175.0"), NOISE))
    update.reset()
    [after] = _alerts(clocked, K.ALERT_KEY_PREFIX)
    assert after["detail_key"] == K.DID_NOT_HOLD_UPDATE_DETAIL_KEY



NOISE = "==> Downloading Homebrew API data ✔︎ JSON API packages.arm64_tahoe.jws.json"


def test_a_good_answer_on_stdout_counts_even_when_brew_exits_non_zero_with_progress_on_stderr():
    run = update.BrewRun(1, _outdated_json("0.174.0", "0.175.0"), NOISE)
    found = update._parse_outdated(run, "0.174.0")
    assert (found.update_available, found.latest, found.error) == (True, "0.175.0", None)


def test_through_status_a_non_zero_exit_with_json_is_a_newer_codex(update_world):
    brew = _brew(update_world, outdated=update.BrewRun(1, _outdated_json(), NOISE))
    found = update.status(str(update_world.link), runner=brew)
    assert found.update_available is True and found.latest == "0.174.0"


def test_a_timeout_and_unreadable_output_are_unknown_never_up_to_date():
    timed = update._parse_outdated(update.BrewRun(-1, "", NOISE, timed_out=True), "0.174.0")
    assert timed.update_available is None and "did not finish" in timed.error and "==>" not in timed.error
    empty = update._parse_outdated(update.BrewRun(0, "", ""), "0.174.0")
    assert empty.update_available is None and empty.error
    noise = update._parse_outdated(update.BrewRun(1, "", NOISE), "0.174.0")
    assert noise.update_available is None and "==>" not in noise.error



_SPAWNER = '''
import os, subprocess, sys, time
kid = subprocess.Popen(["/bin/sleep", "600"])
open(sys.argv[0] + ".kid", "w").write(str(kid.pid))
time.sleep(600)
'''


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_the_probe_kills_the_whole_group_it_started_not_only_the_leader(tmp_path):
    host = fakes._script(tmp_path / "host", _SPAWNER)
    pid_file = Path(str(host) + ".kid")
    try:
        assert repair.start_probe(str(host), timeout=1.5) is False
        deadline = time.monotonic() + 3
        kid = int(pid_file.read_text())
        while _alive(kid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(kid), "the helper's own child outlived the probe"
    finally:
        if pid_file.exists() and _alive(int(pid_file.read_text())):
            os.kill(int(pid_file.read_text()), signal.SIGKILL)


class _Stubborn:

    pid = 424242

    def __init__(self) -> None:
        self.waits = 0

    def poll(self):
        return None

    def kill(self) -> None:
        raise AssertionError("the group is signalled, never the bare pid")

    def wait(self, timeout=None):
        self.waits += 1
        raise subprocess.TimeoutExpired("x", timeout)


def test_a_child_that_cannot_be_killed_is_logged_once_and_only_its_own_group_is_signalled():
    sent: List[tuple] = []
    child = _Stubborn()
    probe_child._unkilled.clear()
    probe_child._logged.clear()
    with structlog.testing.capture_logs() as logs:
        for _ in range(3):
            assert probe_child.stop_child(child, killpg=lambda p, s: sent.append((p, s)), getpgid=lambda p: p) is False
    assert [e["event"] for e in logs if e["log_level"] == "warning"] == ["codex_probe_child_unkillable"]
    assert {pid for pid, _sig in sent} == {child.pid} and all(sig == signal.SIGKILL for _p, sig in sent)
    probe_child._unkilled.clear()
    probe_child._logged.clear()


def test_a_child_outside_its_own_group_is_signalled_alone():
    killed: List[int] = []

    class Kid(_Stubborn):
        def kill(self) -> None:
            killed.append(self.pid)

    sent: List[tuple] = []
    probe_child._unkilled.clear()
    probe_child.stop_child(Kid(), killpg=lambda p, s: sent.append((p, s)), getpgid=lambda p: p + 1)
    assert killed == [Kid.pid] and sent == []
    probe_child._unkilled.clear()
    probe_child._logged.clear()



def test_only_the_newest_set_aside_folder_survives_and_only_our_own_names_go(tmp_path):
    codex = _cask(tmp_path)
    parent = codex.parent.parent
    stamps = ["20261201-100000", "20261205-100000", "20261207-120000"]
    for stamp in stamps:
        (parent / f"bin{K.STUCK_INFIX}{stamp}").mkdir()
    (parent / f"bin{K.STUCK_INFIX}notes").mkdir()
    (parent / f"other{K.STUCK_INFIX}20261201-100000").mkdir()
    assert stuck_prune.prune_stuck(str(codex)) == 2
    assert sorted(p.name for p in parent.iterdir()) == sorted(
        ["bin", f"bin{K.STUCK_INFIX}20261207-120000", f"bin{K.STUCK_INFIX}notes", f"other{K.STUCK_INFIX}20261201-100000"])


def test_a_folder_the_swap_journal_names_is_kept(tmp_path):
    codex = _cask(tmp_path)
    parent = codex.parent.parent
    old, new = f"bin{K.STUCK_INFIX}20261201-100000", f"bin{K.STUCK_INFIX}20261207-120000"
    (parent / old).mkdir()
    (parent / new).mkdir()
    journal = RepairState(None)
    journal.begin_swap(str(codex.parent), str(parent / old))
    assert stuck_prune.prune_stuck(str(codex), journal=journal) == 0
    assert (parent / old).is_dir()


def test_repeated_repairs_leave_one_set_aside_folder(clocked):
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK] * 3
    for _ in range(3):
        runtime.check_now()
        _advance(clocked, 31 * MIN)
    runtime.check_now()
    stuck = [n for n in _siblings(clocked.codex) if K.STUCK_INFIX in n]
    assert len(clocked.attempts) == 3 and len(stuck) == 1


def test_a_non_cask_install_is_never_pruned(tmp_path):
    codex = fakes.make_install(tmp_path / "plain", host="answers")
    (codex.parent.parent / f"bin{K.STUCK_INFIX}20261201-100000").mkdir()
    assert stuck_prune.prune_stuck(str(codex)) == 0
