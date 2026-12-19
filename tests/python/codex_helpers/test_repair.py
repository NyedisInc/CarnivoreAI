
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List

import pytest

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import repair
from tests.python.codex_helpers import fakes


def _cask(tmp_path: Path, version: str = "0.174.0") -> Path:
    folder = tmp_path / K.CASK_ROOT_DIR / K.CASK_NAME / version / K.CASK_BIN_DIR
    folder.mkdir(parents=True)
    for name in K.HELPER_NAMES:
        (folder / name).write_text(f"#!/bin/sh\necho {name}\n")
        (folder / name).chmod(0o755)
    return folder / "codex"


def _listing(folder: Path) -> dict:
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir())}


FRESH_ANSWERS = lambda path: K.FRESH_INFIX in path  # noqa: E731


def _siblings(codex: Path) -> List[str]:
    return sorted(p.name for p in codex.parent.parent.iterdir() if p.name != K.REPAIR_LOCK_FILE)


def test_swap_puts_a_byte_identical_copy_in_place_and_keeps_the_old_folder(tmp_path):
    codex = _cask(tmp_path)
    before = _listing(codex.parent)
    old_inode = codex.parent.stat().st_ino
    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS)
    assert result.outcome == K.REPAIR_REPAIRED
    assert _listing(codex.parent) == before
    assert os.access(codex, os.X_OK) and codex.stat().st_mode & 0o777 == 0o755
    assert result.kept_at and Path(result.kept_at).stat().st_ino == old_inode
    assert Path(result.kept_at).name.startswith("bin" + K.STUCK_INFIX)
    assert _listing(Path(result.kept_at)) == before
    assert not any(K.FRESH_INFIX in n for n in _siblings(codex))


def test_a_failed_probe_leaves_bin_untouched_and_removes_only_its_own_fresh_copy(tmp_path):
    codex = _cask(tmp_path)
    before, inode = _listing(codex.parent), codex.parent.stat().st_ino
    probed: List[str] = []

    def prober(path: str) -> bool:
        probed.append(path)
        return K.FRESH_INFIX in path and not path.endswith("codex-exec-server")

    result = repair.repair_install(str(codex), prober=prober)
    assert (result.outcome, result.step) == (K.REPAIR_FAILED, K.STEP_PROBE)
    assert codex.parent.stat().st_ino == inode and _listing(codex.parent) == before
    assert _siblings(codex) == ["bin"]
    assert probed[0].startswith(str(codex.parent) + os.sep) and any(K.FRESH_INFIX in p for p in probed)


def test_a_copy_that_differs_from_the_original_is_never_swapped_in(tmp_path):
    codex = _cask(tmp_path)

    def corrupting_copy(src: str, dst: str) -> None:
        repair.copy_tree(src, dst)
        (Path(dst) / "codex").write_text("corrupt")

    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS, copier=corrupting_copy)
    assert (result.outcome, result.step) == (K.REPAIR_FAILED, K.STEP_COMPARE)
    assert _listing(codex.parent)["codex"].startswith(b"#!/bin/sh") and _siblings(codex) == ["bin"]


def test_an_install_outside_a_cask_folder_is_not_touched(tmp_path):
    codex = fakes.make_install(tmp_path / "plain", host="answers")
    before = _listing(codex.parent)
    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS)
    assert result.outcome == K.REPAIR_NOT_CASK
    assert _listing(codex.parent) == before and _siblings(codex) == ["bin"]


def test_a_repair_past_its_time_bound_stops_before_the_swap(tmp_path):
    codex = _cask(tmp_path)
    ticks = iter([0.0, 0.0] + [K.REPAIR_TOTAL_SECONDS + 1] * 20)
    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS, monotonic=lambda: next(ticks))
    assert (result.outcome, result.step) == (K.REPAIR_FAILED, K.STEP_TIMEOUT)
    assert _siblings(codex) == ["bin"]


def test_the_real_start_probe_passes_a_helper_that_runs_and_kills_one_that_hangs(tmp_path):
    codex = fakes.make_install(tmp_path / "probe", host="answers")
    host = str(codex.parent / K.HOST_NAME)
    assert repair.start_probe(host, timeout=5.0) is True
    fakes.set_host(codex, "hangs")
    started = time.monotonic()
    assert repair.start_probe(host, timeout=1.0) is False
    assert time.monotonic() - started < 5.0
    assert not fakes.is_alive(fakes.host_pid(codex)), "the probe kills only its own child, and kills it"


def test_a_missing_helper_probes_as_failed(tmp_path):
    assert repair.start_probe(str(tmp_path / "nope"), timeout=1.0) is False


def test_restore_puts_the_original_back_and_removes_its_own_copy(tmp_path):
    codex = _cask(tmp_path)
    before = _listing(codex.parent)
    result = repair.repair_install(str(codex), prober=FRESH_ANSWERS)
    assert repair.restore(result) is True
    assert _listing(codex.parent) == before
    assert _siblings(codex) == ["bin"], "the original is back and this run's own copy is gone"
