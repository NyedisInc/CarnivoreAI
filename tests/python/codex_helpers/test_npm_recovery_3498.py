
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

import pytest

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import npm_safety, runtime, update
from src.core.codex_helpers.install_kind import describe
from src.core.codex_helpers.update import BrewRun
from tests.python.codex_helpers.fake_npm import make_npm
from tests.python.codex_helpers.test_npm_3498 import _version, npm  # noqa: F401
from tests.python.codex_helpers.test_npm_pending_3498 import backups
from tests.python.codex_helpers.test_npm_safety_3498 import _crash, _recover, db  # noqa: F401

TIMED_OUT = BrewRun(-1, "", "", timed_out=True)


START = 1_800_000_000.0


def _unknown(at: float):
    return update.recover_npm_install(runtime.journal(), runner=lambda a, t, e: TIMED_OUT, now=lambda: at)


def test_unknown_passes_end_the_journal_but_keep_the_backup_of_a_truncated_live_install(npm):
    _crash(npm)
    (describe(str(npm.link)).native_dir / "codex").write_bytes(b"\xcf\xfa\xed\xfe")
    seen = [_unknown(START + n * K.RECOVERY_UNKNOWN_GAP_SECONDS) for n in range(K.RECOVERY_UNKNOWN_PASSES)]
    assert seen == ["unknown", "unknown", "finished"] and runtime.journal().pending_npm() is None
    [kept] = backups(npm)
    assert any((kept / "package").rglob(K.HOST_NAME)), "the good copy is still there"


def test_quick_rechecks_do_not_burn_through_the_unknown_passes(npm):
    _crash(npm)
    for second in range(10):
        assert _unknown(START + second) == "unknown"
    assert runtime.journal().pending_npm()["unknown_passes"] == "1"
    assert _recover(npm) == "finished", "a real answer in between still settles it"


@pytest.mark.parametrize("broken", ["package_json_gone", "version_not_exact", "entry_empty", "native_truncated", "mixed_versions"])
def test_a_partial_live_install_is_never_called_sound(npm, broken):
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    package = npm.prefix / "lib/node_modules/@openai/codex"
    if broken == "package_json_gone":
        (package / "package.json").unlink()
    elif broken == "version_not_exact":
        (package / "package.json").write_text('{"name": "@openai/codex", "version": "lat')
    elif broken == "entry_empty":
        (package / "bin/codex.js").write_text("")
    elif broken == "native_truncated":
        (describe(str(npm.link)).native_dir / "codex").write_bytes(b"\xcf\xfa\xed\xfe")
    else:
        (package / "package.json").write_text('{"name": "@openai/codex", "version": "0.176.0"}')
    assert _recover(npm) == "restored" and _version(npm) == "0.174.0"


def test_damage_nothing_can_see_still_leaves_the_newest_backup(npm):
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    shutil.rmtree(describe(str(npm.link)).native_dir.parent / "codex-resources")
    assert _recover(npm) == "finished"
    assert len(backups(npm)) == 1 and _version(npm) == "0.175.0"


@pytest.mark.parametrize("answer", [TIMED_OUT, BrewRun(127, "", "no node"), BrewRun(-9, "", "")], ids=["timeout", "cannot_run", "killed"])
def test_a_codex_version_run_that_never_finished_is_unknown_not_damage(npm, answer):
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    inner = npm.run
    runner = lambda a, t, e: answer if Path(a[0]).name == "node" else inner(a, t, e)  # noqa: E731
    assert update.recover_npm_install(runtime.journal(), runner=runner) == "unknown" and _version(npm) == "0.175.0"


def test_two_safety_copies_in_one_second_get_two_names(npm):
    def now() -> datetime:
        return datetime(2026, 12, 10, 12)

    info = describe(str(npm.link))
    first = npm_safety.take(info, "0.174.0", "0.175.0", None, now=now)
    second = npm_safety.take(info, "0.174.0", "0.175.0", None, now=now)
    assert first.backup != second.backup and (first.backup / "package").is_dir() and (second.backup / "package").is_dir()
    npm_safety.finish(second, None)
    assert backups(npm) == [second.backup], "the later one of the same second is the newest"
