
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import List

import pytest
import structlog

from src.core.app_alerts import service
from src.core.codex_helpers import alerts, check as check_mod, probe_child, repair, runtime, stuck_prune, update
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.handshake import HandshakeResult
from src.core.codex_helpers.quarantine import HelperFlag
from src.core.codex_helpers.repair_state import RepairState
from src.core.codex_helpers.check import HelperCheck, run_check, identity_of
from tests.python.codex_helpers import fakes
from tests.python.codex_helpers.test_repair import _cask
from tests.python.codex_helpers.test_repair_runtime import _alerts
from tests.python.codex_helpers.test_repeat_repair_3498 import (HOUR, MIN, NOISE, START, _advance, clocked,  # noqa: F401
                                                                 _outdated_json)

KEY = "/c/bin|0.174.0"



def test_two_servers_on_one_file_never_erase_each_others_history(tmp_path):
    path = tmp_path / "state.json"
    first, second = RepairState(path, clock=lambda: START), RepairState(path, clock=lambda: START + 600)
    first.record(KEY, {"outcome": "repaired"})
    second.record(KEY, {"outcome": "repaired"})
    on_disk = RepairState(path)
    assert [a["at"] for a in on_disk.attempts(KEY)] == [START, START + 600]
    first.reload()
    assert len(first.attempts(KEY)) == 2


def test_the_runtime_honors_a_repair_another_server_just_made(clocked):
    clocked.verdicts[:] = [K.HOST_FAILED]
    RepairState(clocked.state, clock=lambda: clocked.now[0]).record(
        f"{clocked.codex.parent}|0.174.0", {"outcome": "repaired", "folder": str(clocked.codex.parent)})
    _advance(clocked, 5 * MIN)
    check = runtime.check_now()
    assert clocked.attempts == [] and check.repair.did_not_hold is True


def test_the_first_record_of_a_key_adds_no_phantom_entry():
    state = RepairState(None, clock=lambda: START)
    state.record(KEY, {"outcome": "repaired"})
    assert [a["outcome"] for a in state.attempts(KEY)] == ["repaired"] and state.attempts(KEY)[0]["at"] == START



def test_over_72_hours_of_a_repair_that_never_holds_it_repairs_three_times_then_stops_with_one_standing_alert(clocked):
    state = {"just_repaired": False}
    real = clocked.attempts

    def checker(identity, version):
        verdict = K.OK if state["just_repaired"] else K.HOST_FAILED
        state["just_repaired"] = False
        return check_mod_fake(identity, version, verdict)

    from tests.python.codex_helpers.test_repair_runtime import _fake_check as check_mod_fake
    runtime._checker = checker  # noqa: SLF001
    original = runtime._repairer  # noqa: SLF001

    def repairer(binary):
        result = original(binary)
        state["just_repaired"] = result.outcome == K.REPAIR_REPAIRED
        return result

    runtime._repairer = repairer  # noqa: SLF001
    for _ in range(72 * 6):
        runtime.check_now()
        _advance(clocked, 10 * MIN)
    assert len(real) == 3
    [alert] = _alerts(clocked, K.ALERT_KEY_PREFIX)
    assert alert["detail_key"] == K.GAVE_UP_DETAIL_KEY
    stuck = [p for p in clocked.codex.parent.parent.iterdir() if K.STUCK_INFIX in p.name]
    assert len(stuck) == 1



def test_the_update_alert_is_raised_once_not_every_pass(clocked, monkeypatch):
    prefix = clocked.codex.parents[4]
    (prefix / "bin").mkdir()
    (prefix / "bin" / "brew").write_text("#!/bin/sh\n")
    update.reset()
    raised: List[str] = []
    real = service.raise_alert
    monkeypatch.setattr(service, "raise_alert", lambda key, **kw: raised.append(key) or real(key, **kw))
    clocked.verdicts[:] = [K.OK]
    runner = lambda *_a: update.BrewRun(1, _outdated_json("0.174.0", "0.175.0"), NOISE)  # noqa: E731
    for _ in range(4):
        update.refresh_notice(runner=runner)
    assert raised.count(K.UPDATE_KEY_PREFIX + "0.175.0") == 1
    update.reset()


def test_the_repair_field_survives_the_next_pass_during_the_watch(clocked):
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK, K.OK]
    runtime.check_now()
    _advance(clocked, 10 * MIN)
    again = runtime.check_now()
    assert again.repair is not None and again.repair.outcome == K.REPAIR_REPAIRED
    [note] = _alerts(clocked, K.REPAIRED_KEY_PREFIX)
    assert note["count"] == 1, "a re-measure is not a new repair: the news alert is not bumped"



@pytest.mark.parametrize("body", ['{"casks": null}', '{"casks": "x"}', '[]', '"x"', '{"casks": 5}'])
def test_a_wrong_shaped_brew_answer_is_unknown_never_up_to_date(body):
    found = update._parse_outdated(update.BrewRun(0, body, ""), "0.174.0")
    assert found.update_available is None and found.error


@pytest.mark.parametrize("raw", [
    {"results": {}, "swap": {}, "history": [1]},
    {"results": {"k": "x"}, "swap": {}, "history": {"k": "x"}},
    {"results": {}, "swap": {}, "history": {"k": [{"at": None, "outcome": "repaired"}, 3, {"at": "x", "outcome": "failed"}]}},
    {"results": [], "history": 5},
    [],
])
def test_a_wrong_shaped_state_file_loads_with_one_log_line_and_never_raises(tmp_path, raw):
    path = tmp_path / "s.json"
    path.write_text(json.dumps(raw))
    with structlog.testing.capture_logs() as logs:
        state = RepairState(path)
    assert state.attempts("k") == [] and state.result("k") is None
    assert len([e for e in logs if e["log_level"] == "warning"]) == 1
    state.record("k", {"outcome": "repaired"})
    assert len(state.attempts("k")) == 1



def test_a_child_removed_from_the_retry_list_by_another_thread_does_not_raise():
    class Racer:
        pid = 31337

        def poll(self):
            probe_child._unkilled.clear()
            return 0

    probe_child._unkilled[:] = [Racer()]
    probe_child._retry_unkilled(lambda *_: None, lambda p: p)
    assert probe_child._unkilled == []



def test_new_names_are_utc_and_old_local_names_still_parse_and_order_correctly(tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        codex = _cask(tmp_path)
        parent = codex.parent.parent
        result = repair.repair_install(str(codex), prober=lambda p: K.FRESH_INFIX in p,
                                       clock=lambda: datetime.fromtimestamp(1_800_000_000))
        assert Path(result.kept_at).name.endswith("Z")
        legacy = parent / f"bin{K.STUCK_INFIX}20270115-160000"
        legacy.mkdir()
        assert stuck_prune.prune_stuck(str(codex)) == 1
        assert Path(result.kept_at).is_dir() and not legacy.exists()
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()



THREE = [HelperFlag(n, f"/x/{n}", "0381", False) for n in K.HELPER_NAMES]


def _check(identity, version, verdict=K.OK, helpers=None) -> HelperCheck:
    return HelperCheck(identity=identity, binary=identity[0], version=version, verdict=verdict,
                       helpers=list(helpers if helpers is not None else THREE),
                       handshake=HandshakeResult(K.HS_READY if verdict == K.OK else K.HS_TIMEOUT, 5))


def test_an_answering_host_with_unapproved_helpers_reports_approval_pending(tmp_path):
    codex = fakes.make_install(tmp_path, host="answers")
    found = run_check(identity_of(str(codex)), "0.175.0", reader=lambda p: "0381;6afe2b09;;x",
                      prober=lambda host: HandshakeResult(K.HS_READY, 5))
    assert found.verdict == K.OK and found.approval_pending == ["codex", "codex-code-mode-host", "codex-exec-server"]
    assert found.to_dict()["approval_pending"] == found.approval_pending
    approved = run_check(identity_of(str(codex)), "0.175.0", reader=lambda p: "03c1;6afe2b09;;x",
                         prober=lambda host: HandshakeResult(K.HS_READY, 5))
    assert approved.approval_pending == []


def test_a_hanging_host_with_any_one_unapproved_helper_is_blocked_never_host_failed():
    for name in K.HELPER_NAMES:
        flags = [HelperFlag(n, f"/x/{n}", "0381" if n == name else "03c1", n != name) for n in K.HELPER_NAMES]
        assert check_mod.judge(flags, HandshakeResult(K.HS_TIMEOUT, 5000)) == K.BLOCKED


@pytest.fixture()
def pending(clocked):
    clocked.flags = list(THREE)
    runtime.install(lambda: str(clocked.codex), lambda _b: "0.175.0", repairer=lambda b: pytest.fail("no swap while pending"),
                    checker=lambda i, v: _check(i, v, helpers=clocked.flags), clock=lambda: clocked.now[0])
    return clocked


def test_one_alert_in_plain_words_no_repair_and_it_clears_when_approved(pending):
    runtime.check_now()
    runtime.check_now(force=True)
    runtime.check_now()
    [alert] = _alerts(pending, K.APPROVAL_KEY_PREFIX)
    assert alert["count"] == 1 and alert["detail_key"] == K.APPROVAL_DETAIL_KEY
    assert alert["params"]["helpers"] == "codex, codex-code-mode-host, codex-exec-server"
    pending.flags[:] = [HelperFlag(n, f"/x/{n}", "03c1", True) for n in K.HELPER_NAMES]
    runtime.check_now()
    assert _alerts(pending, K.APPROVAL_KEY_PREFIX) == []
    assert not pending.attempts


def test_the_approval_words_say_the_macs_own_screen_and_press_open():
    from src.core.notifications.catalog_lines import read_prefixed

    lines = read_prefixed(("app_alert.self_check.codex_approval.", "codex_helpers.row.", "app_alert.self_check.codex_helpers.blocked."))
    for key in (K.APPROVAL_TITLE_KEY, K.APPROVAL_DETAIL_KEY, K.TITLE_KEYS[K.BLOCKED], K.DETAIL_KEYS[K.BLOCKED], K.ROW_KEYS[K.BLOCKED]):
        assert "mac's" in lines[key] and "open" in lines[key] and lines[key] == lines[key].lower()
    assert "once for each" in lines[K.APPROVAL_TITLE_KEY] and "codex-exec-server" in lines[K.APPROVAL_DETAIL_KEY]
