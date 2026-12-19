
from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict

import pytest

from src.core.codex_helpers.repair_state import NPM_JOURNAL_FIELDS, RepairState

ENTRY: Dict[str, str] = {name: "x" for name in NPM_JOURNAL_FIELDS}
DONE = {"outcome": "repaired"}

WRITES: Dict[str, Callable[[RepairState], object]] = {
    "record": lambda s: s.record("k|1", DONE),
    "begin_swap": lambda s: s.begin_swap("/c/bin", "/c/bin.stuck-1"),
    "end_swap": lambda s: s.end_swap(),
}


@pytest.fixture()
def two(tmp_path: Path):
    path = tmp_path / "s.json"
    return RepairState(path), RepairState(path), lambda: RepairState(path)


@pytest.mark.parametrize("write", WRITES)
def test_a_write_keeps_the_npm_journal_another_server_wrote(two, write):
    mine, other, on_disk = two
    other.begin_npm(ENTRY)
    WRITES[write](mine)
    assert on_disk().pending_npm() == ENTRY and mine.pending_npm() == ENTRY


@pytest.mark.parametrize("write", WRITES)
def test_a_write_does_not_bring_back_an_npm_journal_another_server_ended(two, write):
    mine, other, on_disk = two
    mine.begin_npm(ENTRY)
    other.reload()
    other.end_npm()
    WRITES[write](mine)
    assert on_disk().pending_npm() is None


@pytest.mark.parametrize("write", ["record", "begin_npm", "end_npm"])
def test_a_write_keeps_the_swap_journal_another_server_wrote(two, write):
    mine, other, on_disk = two
    other.begin_swap("/c/bin", "/c/bin.stuck-1")
    {**WRITES, "begin_npm": lambda s: s.begin_npm(ENTRY), "end_npm": lambda s: s.end_npm()}[write](mine)
    assert on_disk().pending_swap() == {"folder": "/c/bin", "aside": "/c/bin.stuck-1"}


@pytest.mark.parametrize("write", ["begin_npm", "end_npm", "begin_swap", "end_swap"])
def test_a_journal_write_keeps_the_history_another_server_wrote(two, write):
    mine, other, on_disk = two
    other.record("k|1", DONE)
    {**WRITES, "begin_npm": lambda s: s.begin_npm(ENTRY), "end_npm": lambda s: s.end_npm()}[write](mine)
    assert [a["outcome"] for a in on_disk().attempts("k|1")] == ["repaired"] and on_disk().result("k|1") == DONE
