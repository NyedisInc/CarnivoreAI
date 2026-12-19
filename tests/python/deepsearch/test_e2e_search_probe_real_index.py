
from __future__ import annotations

import asyncio

from src.plugins.save.offload.e2e import model as M, search_probe
from tests.python.deepsearch.test_deepsearch_vault_read import CONV, _again, _capture, _delete_conversation, _indexed, _register, rig  # noqa: F401


def _probe(rig) -> M.Line:  # noqa: F811
    point = rig.vault.manifests.newest(CONV)
    phrase = search_probe.pick_phrase(rig.vault.blobs, point, {})
    assert phrase.phrase and "wombatmain" in phrase.phrase
    return asyncio.run(search_probe.probe(CONV, phrase, search_probe.index_search(rig.world["state"])))


def test_the_probe_passes_only_once_the_conversation_is_served_from_the_vault(rig) -> None:  # noqa: F811
    _indexed(rig)
    _capture(rig)
    _register(rig)
    red = _probe(rig)
    assert red.status == M.FAIL and "from_backup" in red.reason
    _delete_conversation(rig)
    _again(rig)
    green = _probe(rig)
    assert green.status == M.PASS, green.reason


def test_a_probe_with_no_usable_user_line_is_unknown(rig) -> None:  # noqa: F811
    line = asyncio.run(search_probe.probe(CONV, search_probe.Probe(None, "no line"), search_probe.index_search(rig.world["state"])))
    assert line.status == M.UNKNOWN
