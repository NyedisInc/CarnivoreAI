
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.api import codex_helpers_routes  # noqa: E402
from src.api.auth import require_auth  # noqa: E402
from src.core.app_alerts import service  # noqa: E402
from src.core.codex_helpers import constants as K  # noqa: E402
from src.core.codex_helpers import repair, runtime, update  # noqa: E402
from src.core.db import db_path_for  # noqa: E402
from src.core.db_migration import ensure_db_migrated  # noqa: E402
from src.core.mcp import tools  # noqa: E402
from src.core.notifications.catalog_lines import read_prefixed  # noqa: E402
from tests.python.codex_helpers import fakes  # noqa: E402
from tests.python.codex_helpers.test_repair import _cask  # noqa: E402
from tests.python.codex_helpers.test_repair_runtime import _fake_check  # noqa: E402


def _outdated_json(installed: str = "0.173.0", latest: str = "0.174.0") -> str:
    return json.dumps({"formulae": [], "casks": [{"name": "codex", "installed_versions": [installed],
                                                   "current_version": latest}]})


class Brew:

    def __init__(self, prefix: Path, outdated: update.BrewRun, upgrade: update.BrewRun, installs: str = "") -> None:
        self.prefix, self.outdated, self.upgrade, self.installs = prefix, outdated, upgrade, installs
        self.calls: List[dict] = []

    def __call__(self, argv, timeout, env) -> update.BrewRun:
        self.calls.append({"argv": list(argv), "timeout": timeout, "env": dict(env)})
        if argv[1] == "outdated":
            return self.outdated
        if self.installs and self.upgrade.returncode == 0:
            folder = self.prefix / K.CASK_ROOT_DIR / K.CASK_NAME / self.installs / K.CASK_BIN_DIR
            folder.mkdir(parents=True)
            for name in K.HELPER_NAMES:
                (folder / name).write_text(f"#!/bin/sh\necho {name}\n")
            link = self.prefix / "bin" / "codex"
            link.unlink()
            link.symlink_to(folder / "codex")
        return self.upgrade


def _version_of(binary: str) -> str:
    return Path(os.path.realpath(binary)).parts[-3]


@pytest.fixture()
def world(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    db = db_path_for(state)
    service.configure(db, None)
    codex = _cask(tmp_path)
    old = codex.parent.parent.with_name("0.173.0")
    codex.parent.parent.rename(old)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "brew").write_text("#!/bin/sh\n")
    link = tmp_path / "bin" / "codex"
    link.symlink_to(old / K.CASK_BIN_DIR / "codex")
    verdicts: List[str] = ["ok"]
    runtime.install(lambda: str(link), _version_of,
                    checker=lambda i, v: _fake_check(i, v, verdicts.pop(0) if len(verdicts) > 1 else verdicts[0]),
                    repairer=lambda b: repair.repair_install(b, prober=lambda p: K.FRESH_INFIX in p))
    update.reset()
    yield SimpleNamespace(prefix=tmp_path, link=link, db=db, verdicts=verdicts)
    runtime.uninstall()
    update.reset()
    service.configure(None, None)


def _brew(world, outdated=None, upgrade=None, installs="0.174.0") -> Brew:
    ok = update.BrewRun(0, "", "")
    return Brew(world.prefix, outdated or update.BrewRun(0, _outdated_json(), ""), upgrade or ok, installs)


def test_a_newer_cask_is_reported_and_the_answer_is_cached(world):
    brew = _brew(world)
    first = update.status(str(world.link), runner=brew)
    again = update.status(str(world.link), runner=brew)
    assert (first.applicable, first.update_available, first.installed, first.latest) == (True, True, "0.173.0", "0.174.0")
    assert again == first and len(brew.calls) == 1
    assert brew.calls[0]["argv"] == [str(world.prefix / "bin" / "brew"), "outdated", "--cask", "--json=v2", "codex"]
    assert brew.calls[0]["timeout"] == K.UPDATE_CHECK_TIMEOUT_SECONDS and "sudo" not in " ".join(brew.calls[0]["argv"])
    update.status(str(world.link), runner=brew, force=True)
    assert len(brew.calls) == 2


def test_nothing_outdated_means_no_update(world):
    brew = _brew(world, outdated=update.BrewRun(0, json.dumps({"formulae": [], "casks": []}), ""))
    assert update.status(str(world.link), runner=brew).update_available is False


def test_a_failed_or_timed_out_brew_is_an_error_not_an_answer_and_is_not_cached(world):
    brew = _brew(world, outdated=update.BrewRun(1, "", "no network", timed_out=False))
    first = update.status(str(world.link), runner=brew)
    assert first.update_available is None and first.error
    update.status(str(world.link), runner=brew)
    assert len(brew.calls) == 2


def test_an_install_outside_a_cask_never_runs_brew(tmp_path, world):
    plain = fakes.make_install(tmp_path / "plain", host="answers")
    brew = _brew(world)
    assert update.status(str(plain), runner=brew).applicable is False
    result = update.upgrade(str(plain), runner=brew)
    assert result.outcome == update.NOT_APPLICABLE and brew.calls == []


def test_upgrade_runs_brew_then_checks_the_new_version(world):
    brew = _brew(world)
    result = update.upgrade(str(world.link), runner=brew)
    [call] = brew.calls
    assert call["argv"] == [str(world.prefix / "bin" / "brew"), "upgrade", "--cask", "codex"]
    assert call["timeout"] == K.UPGRADE_TIMEOUT_SECONDS
    assert (result.outcome, result.old_version, result.new_version, result.repaired) == ("updated", "0.173.0", "0.174.0", False)
    assert result.verdict == K.OK


def test_upgrade_reports_the_automatic_repair(world):
    world.verdicts[:] = ["host_failed", "ok"]
    result = update.upgrade(str(world.link), runner=_brew(world))
    assert result.outcome == "updated" and result.repaired is True and result.kept_at


def test_a_failed_brew_is_a_failure_with_its_text_and_checks_nothing(world):
    brew = _brew(world, upgrade=update.BrewRun(1, "", "Error: download failed"), installs="")
    result = update.upgrade(str(world.link), runner=brew)
    assert result.outcome == "failed" and "download failed" in result.detail and result.new_version == "0.173.0"


def test_a_second_upgrade_while_one_runs_is_refused(world):
    assert update._upgrade_lock.acquire(blocking=False)  # noqa: SLF001
    try:
        with pytest.raises(update.UpdateBusy):
            update.upgrade(str(world.link), runner=_brew(world))
    finally:
        update._upgrade_lock.release()  # noqa: SLF001


def test_the_update_notice_carries_the_button_and_clears_when_installed(world):
    brew = _brew(world)
    update.refresh_notice(runner=brew)
    [row] = [a for a in service.list_view(world.db, include_closed=False, limit=20)["alerts"] if a["key"].startswith(K.UPDATE_KEY_PREFIX)]
    button = next(a for a in row["actions"] if a["id"] == "update_codex")
    assert button["route"] == "/agents/codex/update" and button["method"] == "POST" and row["kind"] == "fyi"
    update.upgrade(str(world.link), runner=brew)
    open_now = [a for a in service.list_view(world.db, include_closed=False, limit=20)["alerts"] if a["key"].startswith(K.UPDATE_KEY_PREFIX)]
    assert open_now == []


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(codex_helpers_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: None
    return TestClient(app)


def test_the_routes_answer_status_and_update(world, monkeypatch):
    brew = _brew(world)
    monkeypatch.setattr(update, "_default_runner", brew)
    body = _client().get("/api/v1/agents/codex/update").json()
    assert body["update_available"] is True and body["latest"] == "0.174.0"
    done = _client().post("/api/v1/agents/codex/update").json()
    assert done["outcome"] == "updated" and done["new_version"] == "0.174.0"


def test_the_update_route_answers_a_coded_refusal_when_busy_and_a_coded_failure_when_brew_fails(world, monkeypatch):
    monkeypatch.setattr(update, "_default_runner", _brew(world, upgrade=update.BrewRun(1, "", "boom"), installs=""))
    failed = _client().post("/api/v1/agents/codex/update")
    assert failed.status_code == 502 and failed.json()["detail"]["code"] == "codex_update_failed"
    assert update._upgrade_lock.acquire(blocking=False)  # noqa: SLF001
    try:
        busy = _client().post("/api/v1/agents/codex/update")
    finally:
        update._upgrade_lock.release()  # noqa: SLF001
    assert busy.status_code == 409 and busy.json()["detail"]["code"] == "codex_update_running"


def test_the_update_routes_require_auth():
    app = FastAPI()
    app.include_router(codex_helpers_routes.router, prefix="/api/v1")
    assert TestClient(app).post("/api/v1/agents/codex/update").status_code in (401, 403)


def test_the_mcp_tools_exist_and_the_upgrade_is_a_write():
    names = set(tools.tool_names())
    assert {"codex_update_status", "codex_update"} <= names
    assert "codex_update" in tools.WRITE_TOOLS and "codex_update_status" not in tools.WRITE_TOOLS


def test_the_update_copy_is_plain_lowercase_and_warns_open_sessions():
    lines = read_prefixed(("app_alert.self_check.codex_update.", "app_alert.action.update_codex", "app_alert.codex_update.",
                           "notify.copy.alert.self_check.codex_update_available"))
    assert lines["app_alert.action.update_codex"] == "update codex"
    assert "restart open codex sessions" in lines["app_alert.action.update_codex.done"]
    for text in lines.values():
        assert text == text.lower() and not re.search("[–—]", text)
