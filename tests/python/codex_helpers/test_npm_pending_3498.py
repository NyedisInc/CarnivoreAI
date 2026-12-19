
from __future__ import annotations

import os
from pathlib import Path
from typing import List

import pytest

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import npm_recovery, npm_safety, npm_update, runtime, update
from src.core.codex_helpers.install_kind import describe
from src.core.codex_helpers.update import BrewRun
from tests.python.codex_helpers.fake_npm import make_npm
from tests.python.codex_helpers.test_npm_3498 import NO_FLAG, READY, _upgrade, _version, npm  # noqa: F401
from tests.python.codex_helpers.test_npm_safety_3498 import _crash, db  # noqa: F401


def backups(npm) -> List[Path]:
    return sorted((npm.prefix / "lib").glob(K.BACKUP_PREFIX + "*"))


def _host(npm) -> Path:
    return describe(str(npm.link)).native_dir / K.HOST_NAME


def _repair(npm):
    npm.stage.mkdir(exist_ok=True)
    return npm_update.repair_install(str(npm.link), runner=npm.run, prober=READY, reader=NO_FLAG, start_prober=lambda p: False,
                                     stage_root=str(npm.stage), journal=runtime.journal())


@pytest.mark.parametrize("action", ["update", "repair"])
def test_no_second_npm_runs_while_an_earlier_one_still_does(npm, action):
    _crash(npm)
    npm_recovery.note_child(runtime.journal(), os.getpid())
    before = runtime.journal().pending_npm()
    result = _upgrade(npm) if action == "update" else _repair(npm)
    assert result.outcome == (update.FAILED if action == "update" else K.REPAIR_SKIPPED)
    assert "an earlier install is still being settled" in result.detail
    assert npm.run.installs() == [] and runtime.journal().pending_npm() == before and len(backups(npm)) == 1


def test_a_pending_good_copy_goes_back_before_a_new_update_starts(npm, db):
    _crash(npm)
    _host(npm).unlink()
    inner = npm.run

    def runner(argv, timeout, env):
        if len(argv) > 1 and argv[1] == "install" and argv[argv.index("--prefix") + 1] == str(npm.prefix):
            return BrewRun(1, "", "network")
        return inner(argv, timeout, env)

    npm.stage.mkdir()
    result = update.upgrade(str(npm.link), runner=runner, prober=READY, reader=NO_FLAG, stage_root=str(npm.stage))
    assert result.outcome == update.FAILED and _version(npm) == "0.174.0"
    assert _host(npm).is_file(), "codex works again: the good copy was put back, not orphaned"
    assert runtime.journal().pending_npm() is None


def test_an_update_goes_on_once_the_earlier_install_is_settled(npm):
    _crash(npm)
    result = _upgrade(npm)
    assert result.outcome == update.UPDATED and _version(npm) == "0.175.0" and runtime.journal().pending_npm() is None


def test_a_safety_copy_is_never_taken_over_a_pending_journal(npm):
    info = _crash(npm)
    with pytest.raises(npm_safety.SnapshotError, match="still being settled"):
        npm_safety.take(info, "0.174.0", "0.176.0", runtime.journal())
    assert runtime.journal().pending_npm()["target"] == "0.175.0" and len(backups(npm)) == 1


def test_an_install_left_unsettled_after_the_first_pass_is_settled_by_a_later_one(npm):
    runtime.check_now()
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    seen = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(update, "recover_npm_install", lambda journal, **kw: seen.append(journal.pending_npm()["target"]))
        runtime.check_now()
    assert seen == ["0.175.0"]
