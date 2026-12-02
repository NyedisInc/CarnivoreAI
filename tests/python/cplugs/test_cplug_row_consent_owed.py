
from __future__ import annotations

from tests.python.api_keys.conftest import bearer, client, key_store, owner_jwt  # noqa: F401
from tests.python.cplugs.test_cplug_sideload import world  # noqa: F401
from tests.python.cplugs.test_cplug_sideload_reapprove import CPLUG, consent_body, consented_then_edited, row, spawned  # noqa: F401


def test_an_off_plugin_with_unconsented_code_says_so_on_its_row(world, spawned):  # noqa: F811
    w = world
    consented_then_edited(w)
    r = w.client.put(CPLUG, json={"revision": row(w)["revision"], "enabled": False}, headers=w.owner)
    assert r.status_code == 200, r.text
    off = row(w)
    assert off["state"] == "disabled", off
    assert off["consent_owed"] is True, off


def test_consent_given_clears_it(world, spawned):  # noqa: F811
    w = world
    consented_then_edited(w)
    assert row(w)["consent_owed"] is True
    body = {"revision": row(w)["revision"], "grants": {"app": ["notify"]}, "consent": consent_body(w)}
    assert w.client.put(CPLUG, json=body, headers=w.owner).status_code == 200
    assert row(w)["consent_owed"] is False


def test_an_off_plugin_approves_its_code_and_stays_off(world, spawned):  # noqa: F811
    w = world
    consented_then_edited(w)
    assert w.client.put(CPLUG, json={"revision": row(w)["revision"], "enabled": False}, headers=w.owner).status_code == 200
    assert row(w)["consent_owed"] is True
    body = {"revision": row(w)["revision"], "grants": {"app": ["notify"]}, "consent": consent_body(w)}
    r = w.client.put(CPLUG, json=body, headers=w.owner)
    assert r.status_code == 200, r.text
    after = row(w)
    assert after["consent_owed"] is False, after
    assert after["state"] == "disabled" and after["enabled"] is False, after
