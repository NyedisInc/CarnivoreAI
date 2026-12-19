
from __future__ import annotations

import shutil

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import alerts, runtime
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.install_kind import describe
from src.core.codex_helpers.update import BrewRun
from tests.python.codex_helpers.fake_npm import kill_install, make_npm
from tests.python.codex_helpers.test_launch_and_alerts_3498 import _keys
from tests.python.codex_helpers.test_npm_3498 import _upgrade, npm  # noqa: F401
from tests.python.codex_helpers.test_npm_pending_3498 import backups
from tests.python.codex_helpers.test_npm_safety_3498 import _crash, db  # noqa: F401

OPEN = [K.NPM_RESTORE_KEY_PREFIX + "codex"]


def _break(npm, how: str) -> None:
    if how == "main_program_gone":
        (describe(str(npm.link)).native_dir / "codex").unlink()
    elif how == "bad_signature":
        npm.run.codesign_fails = lambda argv: "broken" if argv[-1].endswith("/codex") else None
    else:
        (npm.prefix / "lib/node_modules/@openai/codex/package.json").unlink()


@pytest.mark.parametrize("how", ["main_program_gone", "bad_signature", "package_json_gone"])
def test_the_alert_of_a_lost_install_stays_open_while_only_the_host_answers(npm, db, how):
    _crash(npm)
    shutil.rmtree(backups(npm)[0])
    _break(npm, how)
    for _pass in range(3):
        assert runtime.check_now().verdict == K.OK, "the host answers all along"
        assert runtime.journal().pending_npm() is None and _keys(db) == OPEN
    npm.run.codesign_fails = lambda argv: None
    make_npm(npm.prefix, "0.175.0")
    runtime.check_now()
    assert _keys(db) == []


def test_a_file_check_without_an_answer_keeps_the_alert_open(npm, db, monkeypatch):
    runtime.check_now()
    alerts.raise_npm_restore_failed("0.174.0", "npm ...")
    with monkeypatch.context() as patch:
        patch.setattr("src.core.codex_helpers.update._default_runner", lambda a, t, e: BrewRun(-1, "", "", timed_out=True))
        runtime.check_now(force=True)
        runtime.check_now()
        assert _keys(db) == OPEN
    runtime.check_now()
    assert _keys(db) == [], "a cached ok closes it too, once the files are proven"


def test_a_restore_nobody_could_prove_keeps_the_waiting_alert_open(npm, db, monkeypatch):
    _crash(npm)
    alerts.raise_npm_waiting("0.174.0")
    kill_install(npm.prefix, "package_gone")
    with monkeypatch.context() as patch:
        patch.setattr("src.core.codex_helpers.update._default_runner", lambda a, t, e: BrewRun(-1, "", "", timed_out=True))
        runtime.check_now()
        assert runtime.journal().pending_npm() is None and _keys(db) == [K.NPM_RESTORE_KEY_PREFIX + "waiting"]
    runtime.check_now()
    assert _keys(db) == []


def test_the_files_are_checked_only_while_the_alert_is_open_and_never_by_a_launch(npm, db):
    runtime.check_now()
    runtime.check_now(force=True)
    assert npm.run.calls == [], "nothing to close, so no process runs"
    alerts.raise_npm_restore_failed("0.174.0", "npm ...")
    runtime.forget_checks()
    runtime.before_launch()
    assert npm.run.calls == [] and _keys(db) == OPEN


def test_a_dismissed_alert_is_news_again_after_a_proven_install(npm, db):
    alerts.raise_npm_restore_failed("0.174.0", "npm ...")
    service.dismiss(db, service.list_view(db, include_closed=False, limit=5)["alerts"][0]["id"])
    assert _upgrade(npm).outcome == "updated"
    alerts.raise_npm_restore_failed("0.175.0", "npm ...")
    assert _keys(db) == OPEN
