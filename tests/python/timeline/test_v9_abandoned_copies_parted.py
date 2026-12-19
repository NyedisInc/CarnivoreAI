
from __future__ import annotations

from pathlib import Path
from typing import Dict

import pytest

from tests.python.timeline.test_reader_mismatches_v9 import Recorder
from tests.python.timeline.test_v9_copy_evidence_ranges import _two

ASYNC = {"isAsync": True, "status": "async_launched", "agentId": "a1"}


def _head(rec: Recorder) -> None:
    rec.do("human")
    rec.do("call", "Agent", "toolu_a", subagent_type="general-purpose")
    rec.do("human", "next prompt")


def _by_file(store) -> Dict[str, str]:  # type: ignore[no-untyped-def]
    got = store.conn.execute("SELECT f.real_path, t.status FROM threads t JOIN files f ON f.file_id = t.file_id WHERE t.thread_kind = 'agent' AND t.tool_use_id = 'toolu_a'")
    return {path: status for path, status in got}


@pytest.mark.parametrize("stale_first", [True, False])
def test_a_copy_that_parted_before_the_late_launch_result_keeps_its_own_guess(tmp_path: Path, stale_first: bool) -> None:
    parted, late = Recorder(), Recorder()
    for rec in (parted, late):
        _head(rec)
    parted.do("human", "went another way")
    parted.do("reply", "own answer")
    late.do("result", "toolu_a", "launched agentId: a1", ASYNC)
    assert _by_file(_two(tmp_path, parted, late, stale_first)) == {"/x/a.jsonl": "abandoned", "/x/b.jsonl": "running"}


@pytest.mark.parametrize("stale_first", [True, False])
def test_a_stale_copy_that_is_a_pure_prefix_still_reads_what_the_other_copy_reads(tmp_path: Path, stale_first: bool) -> None:
    stale, late = Recorder(), Recorder()
    for rec in (stale, late):
        _head(rec)
    late.do("result", "toolu_a", "launched agentId: a1", ASYNC)
    assert _by_file(_two(tmp_path, stale, late, stale_first)) == {"/x/a.jsonl": "running", "/x/b.jsonl": "running"}
