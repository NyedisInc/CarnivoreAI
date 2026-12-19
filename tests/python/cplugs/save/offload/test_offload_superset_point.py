
from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Dict, Tuple

import pytest

from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes, purge, reconcile, restore_routes
from src.plugins.save.offload.move import holding_root
from src.plugins.save.vault.units import Scanner
from tests.python.cplugs.save.offload.test_offload_session import ID, installed, ledger_of, refusal  # noqa: F401
from tests.python.cplugs.save.vault_helpers import World

DAY = 86400.0


def delete_a_tool_result(world: World, conv: str) -> Tuple[Path, str]:
    path = world.transcript(conv).parent / conv / "tool-results" / "t0.txt"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.unlink()
    return path, digest


def chunk_of_extra(world: World, conv: str) -> str:
    point = world.vault.manifests.newest(conv)
    assert point is not None
    return next(f for f in point.files if f.rel.endswith("tool-results/t0.txt")).chunks[0].sha256


def test_a_damaged_vault_chunk_of_a_deleted_file_refuses_the_offload_and_moves_nothing(installed: World) -> None:
    delete_a_tool_result(installed, ID["c3"])
    found = installed.vault.blobs.find(chunk_of_extra(installed, ID["c3"]))
    assert found is not None
    found[0].unlink()
    body = refusal(installed)
    assert body["code"] == C.CODE_VERIFY_FAILED and "t0.txt" in body["detail"]
    assert any(p.is_file() for p in installed.projects.rglob("*")) and not ledger_of(installed).path.exists()


def test_a_cut_off_offload_of_a_superset_point_is_settled_as_offloaded(installed: World) -> None:
    delete_a_tool_result(installed, ID["c3"])
    offload_routes._run("S1", False)
    led = ledger_of(installed)
    for conv in ID.values():
        led.update(conv, state=C.STATE_OFFLOADING)
    homes = {"claude": installed.home, "claude/projects": installed.projects}
    out = reconcile.reconcile(installed.vault, led, homes)
    assert set(out.values()) == {reconcile.OUTCOME_OFFLOADED} and {e.state for e in led.read().values()} == {C.STATE_OFFLOADED}


def test_offload_restore_and_purge_with_a_superset_point(installed: World) -> None:
    _path, digest = delete_a_tool_result(installed, ID["c3"])
    on_disk = sum(1 for p in installed.home.rglob("*") if p.is_file())
    out = offload_routes._run("S1", False)
    assert sum(c.files for c in out.conversations) == on_disk, "the API reports the files that moved"
    entry = ledger_of(installed).get(ID["c3"])
    assert entry is not None and entry.files == len(installed.vault.manifests.newest(ID["c3"]).files)  # type: ignore[union-attr]
    at = min(e.offloaded_at for e in ledger_of(installed).read().values())
    result = purge.run_purge(installed.vault, ledger_of(installed), holding_root(installed.state), now=at + 7.1 * DAY)
    assert sorted(result.purged) == sorted(ID.values()), "every chunk of the point, extras included, re-verifies"
    back = restore_routes.run_restore("S1", None, False)
    assert {c.status for c in back.conversations} == {"written"}
    restored = installed.transcript(ID["c3"]).parent / ID["c3"] / "tool-results" / "t0.txt"
    assert restored.is_file() and hashlib.sha256(restored.read_bytes()).hexdigest() == digest, "the deleted file is written back from the vault"


def _check_rows(world: World, drop_point_bytes: bool = False) -> list:
    from dataclasses import asdict

    from src.plugins.save.offload import restore_check

    totals = restore_check.Totals()
    for entry in ledger_of(world).read().values():
        row = asdict(entry)
        if drop_point_bytes:
            row.pop("point_bytes")
        restore_check.check_conversation(row, world.vault.manifests, world.vault.blobs, totals)
    return totals.failures


def test_restore_check_passes_a_superset_row_and_still_fails_a_wrong_byte_count(installed: World) -> None:
    delete_a_tool_result(installed, ID["c3"])
    offload_routes._run("S1", False)
    assert _check_rows(installed) == []
    led = ledger_of(installed)
    led.update(ID["c3"], point_bytes=1)
    assert [f.kind for f in _check_rows(installed)] == ["bytes_mismatch"]


def test_restore_check_reads_an_old_row_without_point_bytes_as_exact_equality(installed: World) -> None:
    offload_routes._run("S1", False)
    assert _check_rows(installed, drop_point_bytes=True) == []
    ledger_of(installed).update(ID["c3"], bytes=1, point_bytes=None)
    assert [f.kind for f in _check_rows(installed)] == ["bytes_mismatch"]


def test_a_cut_off_offload_whose_held_files_are_short_of_the_moved_bytes_is_not_settled_offloaded(installed: World) -> None:
    offload_routes._run("S1", False)
    led = ledger_of(installed)
    for conv in ID.values():
        led.update(conv, state=C.STATE_OFFLOADING)
    entry = led.get(ID["c3"])
    assert entry is not None
    led.update(ID["c3"], bytes=entry.bytes + 1)
    homes = {"claude": installed.home, "claude/projects": installed.projects}
    out = reconcile.reconcile(installed.vault, led, homes)
    assert out[ID["c3"]] != reconcile.OUTCOME_OFFLOADED
    assert all(out[c] == reconcile.OUTCOME_OFFLOADED for c in ID.values() if c != ID["c3"])
