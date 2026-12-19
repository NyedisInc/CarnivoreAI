
from __future__ import annotations

from typing import List

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import constants as K
from src.core.codex_helpers import npm_version, runtime, update
from src.core.codex_helpers.install_kind import describe
from src.core.codex_helpers.update import BrewRun
from tests.python.codex_helpers.fake_npm import make_npm
from tests.python.codex_helpers.test_npm_3498 import _upgrade, npm  # noqa: F401
from tests.python.codex_helpers.test_npm_safety_3498 import db  # noqa: F401


def _offers(db) -> List[str]:
    return [a["key"] for a in service.list_view(db, include_closed=False, limit=20)["alerts"] if a["key"].startswith(K.UPDATE_KEY_PREFIX)]


def test_a_cached_answer_is_dropped_once_another_version_is_installed(npm):
    first = update.status(str(npm.link), runner=npm.run)
    assert first.update_available and update.cached_latest(str(npm.link)) == "0.175.0"
    make_npm(npm.prefix, "0.175.0")
    assert update.cached_latest(str(npm.link)) is None
    assert update.cached_latest("ignored", key=describe(str(npm.link)).cache_key) is None
    found = update.status(str(npm.link), runner=npm.run)
    assert (found.update_available, found.installed, found.latest) == (False, "0.175.0", None)


def test_nothing_installed_is_answered_as_current_with_no_restart(npm):
    npm.run.view = "0.174.0"
    result = _upgrade(npm)
    assert result.outcome == update.CURRENT and npm.run.installs() == []
    assert result.restart_open_sessions is False and result.old_version == result.new_version == "0.174.0"


def test_a_stale_offer_clears_on_the_next_check_even_when_npm_cannot_be_asked(npm, db):
    update.refresh_notice(runner=npm.run)
    assert _offers(db) == [K.UPDATE_KEY_PREFIX + "0.175.0"]
    make_npm(npm.prefix, "0.175.0")
    runtime.check_now()
    assert _offers(db) == []
    update.refresh_notice(runner=lambda a, t, e: BrewRun(1, "", "offline"))
    assert _offers(db) == []


def test_an_offer_newer_than_the_installed_version_stays(npm, db):
    update.refresh_notice(runner=npm.run)
    runtime.check_now(force=True)
    assert _offers(db) == [K.UPDATE_KEY_PREFIX + "0.175.0"]


def test_the_offer_comes_back_after_the_owner_goes_back_to_the_older_version(npm, db):
    update.refresh_notice(runner=npm.run)
    make_npm(npm.prefix, "0.175.0")
    runtime.check_now()
    make_npm(npm.prefix, "0.174.0")
    update.refresh_notice(runner=npm.run)
    assert _offers(db) == [K.UPDATE_KEY_PREFIX + "0.175.0"]


@pytest.mark.parametrize("latest, installed, newer", [
    ("0.175.0", "0.175.0-alpha.2", True), ("0.175.0-alpha.2", "0.175.0", False), ("0.175.0-alpha.10", "0.175.0-alpha.2", True),
    ("0.175.0-beta", "0.175.0-alpha.9", True), ("0.175.0-alpha.1", "0.175.0-alpha", True), ("0.175.0", "0.175.0", False),
    ("0.9.0", "0.175.0", False), ("odd", "0.175.0", True)])
def test_versions_compare_by_the_semantic_version_rules(latest, installed, newer):
    assert npm_version.is_newer(latest, installed) is newer
