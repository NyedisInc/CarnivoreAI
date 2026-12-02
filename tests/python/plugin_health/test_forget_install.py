
from __future__ import annotations

import asyncio
import shutil

from src.core.plugin_health.gather import build_report
from src.plugins.host import identity, prune_gone, registry_store, sidecar_registry
from tests.python.api_keys.conftest import bearer, client, key_store, owner_jwt  # noqa: F401
from tests.python.plugin_health.test_deleted_folder_is_gone_data_kept import CATALOG, LOCAL, served, tree  # noqa: F401

FORGET = "/api/v1/cplug-owner/forget"


def post(w, name):
    return w.client.post(FORGET, json={"name": name}, headers=w.owner)


def items_of(w) -> dict:
    return (registry_store.load_document(w.state) or {}).get("items", {})


def trash_folders(w, tmp_path) -> None:
    trash = tmp_path / "Trash"
    trash.mkdir()
    shutil.move(str(w.source), str(trash / "gonedev"))
    shutil.move(str(w.code), str(trash / "gonecat"))
    assert asyncio.run(prune_gone.prune_pass(w.rt)) == [CATALOG, LOCAL]


def test_a_plugin_that_still_has_its_folder_is_refused_and_untouched(served):
    w = served
    before = (tree(w.code), set(items_of(w)), {r.name for r in identity.installs(w.state)})
    for name in ("gonecat", "gonedev"):
        res = post(w, name)
        assert res.status_code == 409, res.text
        assert res.json()["detail"]["code"] in ("folder_present", "plugin_loaded")
    assert (tree(w.code), set(items_of(w)), {r.name for r in identity.installs(w.state)}) == before


def test_a_loaded_plugin_is_refused_even_when_its_folder_is_gone(served, tmp_path):
    w = served
    shutil.move(str(w.source), str(tmp_path / "away"))
    shutil.move(str(w.code), str(tmp_path / "away-code"))
    res = post(w, "gonedev")
    assert (res.status_code, res.json()["detail"]["code"]) == (409, "plugin_loaded")
    assert "gonedev" in {r.name for r in identity.installs(w.state)}


def test_an_unknown_name_is_404(served):
    res = post(served, "nothing")
    assert (res.status_code, res.json()["detail"]["code"]) == (404, "forget_unknown")


def test_a_dead_record_is_forgotten_and_leaves_the_report(served, tmp_path):
    w = served
    trash_folders(w, tmp_path)
    assert {r.name for r in build_report(w.host, w.rt).removed} == {"gonecat", "gonedev"}
    kept = tree(w.data[CATALOG])
    shutil.rmtree(w.data[LOCAL])
    w.data[LOCAL].mkdir()

    local = post(w, "gonedev")
    assert (local.status_code, local.json()) == (200, {"forgot": "gonedev", "data_folder_removed": True})
    cat = post(w, "gonecat")
    assert (cat.status_code, cat.json()) == (200, {"forgot": "gonecat", "data_folder_removed": False})

    assert identity.installs(w.state) == []
    assert build_report(w.host, w.rt).removed == []
    assert not {"gonecat", "gonedev"} & set(items_of(w))
    assert not w.data[LOCAL].exists() and tree(w.data[CATALOG]) == kept
    assert post(w, "gonedev").status_code == 404
    sidecar_registry.install(None)


def test_the_plugins_list_marks_exactly_the_forgettable_rows(served, tmp_path):
    from src.plugins.host import unloaded_installs

    w = served
    assert [r for r in unloaded_installs.orphans(w.host) if r.get("forgettable")] == []
    trash_folders(w, tmp_path)
    rows = {r["id"]: r for r in unloaded_installs.orphans(w.host)}
    assert rows["gonecat"]["forgettable"] is True and rows["gonedev"]["forgettable"] is True
