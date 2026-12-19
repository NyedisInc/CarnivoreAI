
from __future__ import annotations

import threading
import time
from typing import List

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import alerts, npm_recovery, npm_safety, repair, runtime, wiring
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.check import HelperCheck, identity_of
from src.core.codex_helpers.handshake import HandshakeResult
from src.core.codex_helpers.quarantine import HelperFlag
from src.core.notifications.catalog_lines import read_prefixed
from tests.python.codex_helpers.fake_npm import make_npm
from tests.python.codex_helpers.test_npm_3498 import npm  # noqa: F401
from tests.python.codex_helpers.test_npm_safety_3498 import _crash, _recover, db  # noqa: F401

FLAGGED = [HelperFlag("codex", "/x/codex", "0381", False)]


def _checker(verdicts: List[str], helpers=()):
    return lambda i, v: HelperCheck(identity=i, binary=i[0], version=v, verdict=verdicts[0], helpers=list(helpers), kind=K.KIND_NPM,
                                    handshake=HandshakeResult(K.HS_READY if verdicts[0] == K.OK else K.HS_TIMEOUT, 5))


def _arm(npm, verdicts: List[str], repairer=None, **kw) -> None:
    runtime.install(lambda: str(npm.link), lambda _b: None, clock=lambda: 0.0, checker=_checker(verdicts, kw.pop("helpers", ())),
                    repairer=repairer or (lambda b: repair.RepairResult(K.REPAIR_FAILED, step=K.STEP_COPY)), **kw)


def _keys(db) -> List[str]:
    return sorted(a["key"] for a in service.list_view(db, include_closed=False, limit=50)["alerts"])



def test_a_launch_measures_a_frozen_install_and_leaves_the_repair_to_the_background_pass(npm, db):
    repaired: List[str] = []
    _arm(npm, [K.HOST_FAILED], lambda b: repaired.append(b) or repair.RepairResult(K.REPAIR_FAILED, step=K.STEP_COPY))
    assert runtime.before_launch().verdict == K.HOST_FAILED and repaired == []
    assert _keys(db) == [], "its alert would say carnivore did not repair it; the background pass raises it with the right words"
    runtime.check_now()
    assert len(repaired) == 1
    [alert] = service.list_view(db, include_closed=False, limit=5)["alerts"]
    assert alert["detail_key"] == K.NPM_FAILED_DETAIL_KEY


def test_a_launch_never_waits_for_a_running_repair(npm):
    started, go = threading.Event(), threading.Event()

    def slow_repair(_binary):
        started.set()
        go.wait(20)
        return repair.RepairResult(K.REPAIR_FAILED, step=K.STEP_COPY)

    _arm(npm, [K.HOST_FAILED], slow_repair)
    background = threading.Thread(target=runtime.check_now)
    background.start()
    try:
        assert started.wait(10)
        begun = time.monotonic()
        assert runtime.before_launch() is None
        assert time.monotonic() - begun < 2.0, "it goes ahead at once, not after the wait for a running check"
    finally:
        go.set()
        background.join(20)


def test_a_launch_still_tells_the_owner_about_a_macos_approval(npm, db):
    _arm(npm, [K.BLOCKED], helpers=FLAGGED)
    runtime.before_launch()
    assert _keys(db) == [K.ALERT_KEY_PREFIX + "0.174.0"]



def test_a_passing_check_resolves_the_stall_and_approval_alerts_of_every_other_version(npm, db):
    verdicts = [K.BLOCKED]
    _arm(npm, verdicts)
    runtime.check_now()
    service.raise_alert(K.APPROVAL_KEY_PREFIX + "0.173.0", source=K.ALERT_SOURCE, severity="error", title_key=K.APPROVAL_TITLE_KEY)
    assert len(_keys(db)) == 2
    make_npm(npm.prefix, "0.175.0")
    verdicts[0] = K.OK
    runtime.check_now()
    assert _keys(db) == []


def test_going_back_to_a_version_known_good_resolves_the_alert_of_the_one_that_failed(npm, db):
    verdicts, version = [K.OK], ["0.175.0"]
    runtime.install(lambda: str(npm.link), lambda _b: version[0], clock=lambda: 0.0, checker=_checker(verdicts),
                    repairer=lambda b: repair.RepairResult(K.REPAIR_FAILED))
    runtime.check_now()
    version[0], verdicts[0] = "0.176.0", K.BLOCKED
    runtime.check_now()
    assert _keys(db) == [K.ALERT_KEY_PREFIX + "0.176.0"]
    version[0] = "0.175.0"
    runtime.check_now()
    assert _keys(db) == []


def test_the_restore_failed_alert_clears_once_the_files_are_proven_sound(npm, db):
    _arm(npm, [K.OK])
    runtime.check_now()
    alerts.raise_npm_restore_failed("0.174.0", "npm ...")
    runtime.check_now(force=True)
    assert _keys(db) == []


def test_the_restore_failed_alert_stays_while_the_install_is_still_unsettled(npm, db, monkeypatch):
    _arm(npm, [K.OK])
    _crash(npm)
    monkeypatch.setattr("src.core.codex_helpers.update.recover_npm_install", lambda journal, **kw: "failed")
    alerts.raise_npm_restore_failed("0.174.0", "npm ...")
    runtime.check_now(force=True)
    assert _keys(db) == [K.NPM_RESTORE_KEY_PREFIX + "codex"], "else it would close and page again on every pass"


def test_a_recovery_that_worked_clears_the_restore_failed_alert(npm, db):
    _crash(npm)
    alerts.raise_npm_restore_failed("0.174.0", "npm ...")
    assert _recover(npm) == "finished" and _keys(db) == []



def test_the_staging_sweep_runs_once_in_the_background_pass_never_at_boot(npm, monkeypatch):
    swept: List[int] = []
    monkeypatch.setattr(npm_safety, "sweep_staging", lambda: swept.append(1))
    monkeypatch.setattr("src.core.sessions.codex_update.find_installed_codex", lambda: None)
    wiring.install(object(), loop=None)  # type: ignore[arg-type]
    assert swept == [], "the boot path walks no temp folder"
    runtime.before_launch()
    assert swept == []
    runtime.check_now()
    runtime.check_now()
    assert swept == [1]


def test_a_process_start_reads_the_same_whatever_language_and_time_zone_the_server_has(monkeypatch):
    import os

    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("TZ", "UTC")
    first = npm_recovery.process_start(os.getpid())
    monkeypatch.setenv("LC_ALL", "fr_FR.UTF-8")
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    assert npm_recovery.process_start(os.getpid()) == first


@pytest.mark.parametrize("again", [False, True])
def test_the_repaired_news_of_an_npm_install_says_what_npm_did(npm, again):
    result = repair.RepairResult(K.REPAIR_REPAIRED, did_not_hold=again)
    check = HelperCheck(identity=identity_of(str(npm.link)), binary="/x", version="0.174.0", verdict=K.OK, kind=K.KIND_NPM, repair=result)
    key = alerts.repaired_detail_key(check)
    text = read_prefixed((key,))[key].format(**alerts.params_for(check))
    assert "through npm" in text and "kept at" not in text and "copied the folder" not in text and text == text.lower()
    assert ("did not hold" in text) is again
