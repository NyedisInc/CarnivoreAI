
from __future__ import annotations

import json
from pathlib import Path

import structlog

from src.core.app_alerts import service
from src.core.codex_helpers import constants as K
from src.core.codex_helpers import repair, runtime
from src.core.codex_helpers.check import HelperCheck
from src.core.codex_helpers.handshake import HandshakeResult
from src.core.codex_helpers.quarantine import HelperFlag
from src.core.codex_helpers.repair_state import RepairState
from tests.python.codex_helpers.test_repair_runtime import _alerts
from tests.python.codex_helpers.test_repeat_repair_3498 import HOUR, MIN, START, _advance, clocked  # noqa: F401
from tests.python.codex_helpers.test_review_3498 import THREE


def _check(identity, version, flags) -> HelperCheck:
    return HelperCheck(identity=identity, binary=identity[0], version=version, verdict=K.OK, helpers=list(flags),
                       handshake=HandshakeResult(K.HS_READY, 5))


def test_an_unreadable_flag_leaves_the_approval_alert_as_it_was(clocked, monkeypatch):
    flags = [list(THREE)]
    runtime.install(lambda: str(clocked.codex), lambda _b: "0.175.0", repairer=lambda b: None,
                    checker=lambda i, v: _check(i, v, flags[0]), clock=lambda: clocked.now[0])
    raised = []
    real = service.raise_alert
    monkeypatch.setattr(service, "raise_alert", lambda key, **kw: raised.append(key) or real(key, **kw))
    runtime.check_now()
    flags[0] = [HelperFlag(n, f"/x/{n}", None, None, readable=False) for n in K.HELPER_NAMES]
    runtime.check_now()
    assert len(_alerts(clocked, K.APPROVAL_KEY_PREFIX)) == 1, "an unreadable pass must not resolve the alert"
    flags[0] = list(THREE)
    runtime.check_now()
    assert [k for k in raised if k.startswith(K.APPROVAL_KEY_PREFIX)] == [raised[0]] and len(raised) == 1, "and not raise it again"


def test_a_wrong_shaped_swap_journal_is_dropped_with_one_log_line_and_boot_recovery_does_not_raise(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"results": {}, "swap": {"folder": 5}}))
    with structlog.testing.capture_logs() as logs:
        state = RepairState(path)
    assert state.pending_swap() is None
    assert len([e for e in logs if e["log_level"] == "warning"]) == 1
    assert repair.recover_journal(state) is False


def _give_up(w) -> None:
    w.verdicts[:] = [K.HOST_FAILED, K.OK] * 3 + [K.HOST_FAILED]
    for _ in range(3):
        runtime.check_now()
        _advance(w, 31 * MIN)
    runtime.check_now()
    assert len(w.attempts) == 3


def test_the_give_up_ends_when_the_installed_files_change_not_on_a_timer(clocked):
    _give_up(clocked)
    for _ in range(4):
        _advance(clocked, 26 * HOUR)
        runtime.check_now()
    assert len(clocked.attempts) == 3
    codex = clocked.codex
    codex.write_text(codex.read_text() + "# the owner reinstalled the same version\n")
    clocked.verdicts[:] = [K.HOST_FAILED, K.OK]
    check = runtime.check_now()
    assert len(clocked.attempts) == 4 and check.verdict == K.OK


def test_the_watch_reloads_what_another_server_wrote(clocked):
    calls = []

    def checker(identity, version):
        calls.append(1)
        return _check(identity, version, [])

    runtime.install(lambda: str(clocked.codex), lambda _b: "0.174.0", repairer=lambda b: None, checker=checker,
                    state_path=clocked.state, clock=lambda: clocked.now[0])
    runtime.check_now()
    runtime.check_now()
    assert len(calls) == 1, "a plain ok is cached"
    RepairState(clocked.state, clock=lambda: clocked.now[0]).record(
        f"{clocked.codex.parent}|0.174.0", {"outcome": "repaired", "folder": str(clocked.codex.parent)})
    runtime.check_now()
    assert len(calls) == 2, "another server repaired: this one measures again instead of showing a cached ok"
