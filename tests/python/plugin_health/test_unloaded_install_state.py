
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.core.plugin_health import model
from src.core.plugin_health.gather import build_report
from src.plugins.host import identity, sidecar_registry, unloaded_installs
from src.plugins.host import state as owner_state
from tests.python.plugin_health.world import make_world

ITEM = "carnivore/oldone"


@pytest.fixture
def world(tmp_path):
    w = make_world(tmp_path, real_host=True)
    try:
        yield w
    finally:
        sidecar_registry.install(None)


def strand(w, *, old_format: bool) -> None:
    code = w.install_catalog(ITEM, enabled=True)
    (code / "carnivore.json").unlink()
    if old_format:
        (code / "cplug.json").write_text(json.dumps({"schema": 1, "id": "oldone", "version": "1.0.0"}))
    else:
        (code / "carnivore.json").write_text("{not json")
    w.rt.load_registry()


def index_with(w, digest: str) -> None:
    item = SimpleNamespace(id=ITEM, versions=[SimpleNamespace(digest=digest)])
    snap = SimpleNamespace(verified=SimpleNamespace(items=(item,)))
    cache = SimpleNamespace(snapshot=lambda: snap)
    w.rt.app.state.services = SimpleNamespace(catalog=SimpleNamespace(index_cache=cache))


def row_of(report):
    return next(r for r in report.rows if r.id == ITEM)


def test_live_install_that_did_not_load_is_not_removed(world) -> None:
    strand(world, old_format=False)
    world.state.joinpath(owner_state.STATE_DIR_NAME).mkdir(exist_ok=True)
    rows = [r for r in unloaded_installs.orphans(world.host) if r["id"] == "oldone"]
    assert [r["state"] for r in rows] == ["unavailable"]
    assert rows[0]["publisher"] == "carnivore" and rows[0]["runtime"] == "sidecar"


def test_tombstoned_install_is_still_removed(world) -> None:
    strand(world, old_format=False)
    identity.mark_removed(world.state, "oldone", version="1.0.0", publisher_key_id="KEYOK", removed_at="2026-12-01T00:00:00Z")
    world.state.joinpath(owner_state.STATE_DIR_NAME).mkdir(exist_ok=True)
    rows = [r for r in unloaded_installs.orphans(world.host) if r["id"] == "oldone"]
    assert [r["state"] for r in rows] == ["removed"]


def test_old_format_with_newer_version_offers_the_update(world) -> None:
    strand(world, old_format=True)
    index_with(world, "newdigest")
    row = row_of(build_report(world.host, world.rt))
    assert (row.word, row.reason, row.button) == (model.WORD_HELD, model.REASON_OLD_FORMAT, model.BUTTON_UPDATE_TO_FIX)


def test_old_format_with_no_newer_version_says_so(world) -> None:
    strand(world, old_format=True)
    index_with(world, "d")
    row = row_of(build_report(world.host, world.rt))
    assert (row.word, row.reason, row.button) == (model.WORD_HELD, model.REASON_OLD_FORMAT_NO_UPDATE, model.BUTTON_SHOW_LOG)


def test_broken_new_format_stays_manifest_invalid(world) -> None:
    strand(world, old_format=False)
    row = row_of(build_report(world.host, world.rt))
    assert (row.reason, row.button) == (model.REASON_MANIFEST_INVALID, model.BUTTON_SHOW_LOG)
