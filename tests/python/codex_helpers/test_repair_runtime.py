
from __future__ import annotations

import functools
import re
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import constants as K
from src.core.codex_helpers import repair, runtime
from src.core.codex_helpers.check import HelperCheck
from src.core.codex_helpers.handshake import HandshakeResult
from src.core.codex_helpers.quarantine import HelperFlag
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.notifications.catalog_lines import read_prefixed
from tests.python.codex_helpers.test_repair import _cask, _listing, _siblings


def _fake_check(identity, version, verdict: str) -> HelperCheck:
    flags = [HelperFlag(K.HOST_NAME, "/x", "0381", False)] if verdict == K.BLOCKED else []
    hs = HandshakeResult(K.HS_READY if verdict == K.OK else K.HS_TIMEOUT, 5)
    return HelperCheck(identity=identity, binary=identity[0], version=version, verdict=verdict, helpers=flags, handshake=hs)


@pytest.fixture()
def world(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    db = db_path_for(state)
    service.configure(db, None)
    codex = _cask(tmp_path)
    attempts: List[str] = []
    verdicts: List[str] = []

    def repairer(binary: str) -> repair.RepairResult:
        attempts.append(binary)
        return repair.repair_install(binary, prober=lambda path: K.FRESH_INFIX in path)

    def checker(identity, version):
        return _fake_check(identity, version, verdicts.pop(0) if len(verdicts) > 1 else verdicts[0])

    runtime.install(lambda: str(codex), lambda _b: "0.174.0", checker=checker, repairer=repairer)
    yield SimpleNamespace(db=db, codex=codex, attempts=attempts, verdicts=verdicts)
    runtime.uninstall()
    service.configure(None, None)


def _alerts(world, prefix: str) -> List[dict]:
    return [a for a in service.list_view(world.db, include_closed=False, limit=50)["alerts"] if a["key"].startswith(prefix)]


def test_a_stalled_host_is_repaired_rechecked_and_reported(world):
    before = _listing(world.codex.parent)
    world.verdicts[:] = [K.HOST_FAILED, K.OK]
    check = runtime.check_now()
    assert check.verdict == K.OK and check.repair.outcome == K.REPAIR_REPAIRED
    assert _listing(world.codex.parent) == before and any(K.STUCK_INFIX in n for n in _siblings(world.codex))
    assert _alerts(world, K.ALERT_KEY_PREFIX) == []
    [note] = _alerts(world, K.REPAIRED_KEY_PREFIX)
    assert note["params"]["kept_at"] == check.repair.kept_at and note["detail_key"] == K.REPAIRED_DETAIL_KEY


def test_a_swap_whose_recheck_still_fails_is_put_back(world):
    before = _listing(world.codex.parent)
    world.verdicts[:] = [K.HOST_FAILED]
    check = runtime.check_now()
    assert check.verdict == K.HOST_FAILED
    assert (check.repair.outcome, check.repair.step) == (K.REPAIR_FAILED, K.STEP_RECHECK)
    assert _listing(world.codex.parent) == before
    assert _siblings(world.codex) == ["bin"] and check.repair.restored is True
    [alert] = _alerts(world, K.ALERT_KEY_PREFIX)
    assert alert["detail_key"] == K.REPAIR_FAILED_DETAIL_KEY and alert["params"]["step"] == K.STEP_RECHECK


def test_one_repair_per_version_and_folder(world):
    world.verdicts[:] = [K.HOST_FAILED]
    runtime.check_now()
    runtime.check_now(force=True)
    runtime.check_now(force=True)
    assert len(world.attempts) == 1


def test_a_helper_waiting_on_a_macos_approval_is_not_repaired(world):
    world.verdicts[:] = [K.BLOCKED]
    check = runtime.check_now()
    assert check.verdict == K.BLOCKED and check.repair is None and world.attempts == []
    assert _siblings(world.codex) == ["bin"]


def test_a_non_cask_install_gets_the_alert_only(tmp_path, world):
    from tests.python.codex_helpers import fakes

    plain = fakes.make_install(tmp_path / "plain", host="answers")
    runtime.install(lambda: str(plain), lambda _b: "0.174.0",
                    checker=lambda i, v: _fake_check(i, v, K.HOST_FAILED), repairer=repair.repair_install)
    check = runtime.check_now()
    assert check.verdict == K.HOST_FAILED and check.repair.outcome == K.REPAIR_NOT_CASK
    [alert] = _alerts(world, K.ALERT_KEY_PREFIX)
    assert alert["detail_key"] == K.DETAIL_KEYS[K.HOST_FAILED]


def test_the_alert_copy_reports_the_repair_and_gives_the_fresh_folder_steps():
    lines = read_prefixed(("app_alert.self_check.codex_helpers.", "notify.copy.alert.self_check.codex_helpers_repaired"))
    manual = lines[K.DETAIL_KEYS[K.HOST_FAILED]], lines[K.REPAIR_FAILED_DETAIL_KEY]
    for text in manual:
        for step in ("fresh folder", "cmp", "--help", "rename"):
            assert step in text
        assert "never changes these files" not in text
    assert "{step}" in lines[K.REPAIR_FAILED_DETAIL_KEY]
    assert "{kept_at}" in lines[K.REPAIRED_DETAIL_KEY] and "repaired automatically" in lines[K.REPAIRED_DETAIL_KEY]
    for text in lines.values():
        assert text == text.lower() and not re.search("[–—]", text)
