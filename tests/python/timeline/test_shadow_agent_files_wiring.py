
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from src.core.timeline import index_read, reader_shadow as rs, shadow_agent_files, shadow_subagents as sub
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV


def _parent(tmp_path: Path, files: Dict[str, str]) -> Path:
    parent = tmp_path / "conv.jsonl"
    parent.write_text("{}\n")
    folder = tmp_path / "conv" / "subagents"
    folder.mkdir(parents=True)
    for name, text in files.items():
        (folder / name).write_text(text)
    return parent


def test_agent_files_on_disk_reads_only_transcript_names(tmp_path: Path) -> None:
    parent = _parent(tmp_path, {"agent-a1.jsonl": "", "agent-a2.meta.json": "{}", "notes.txt": "", "agent-a3.jsonl.bak": ""})
    assert shadow_agent_files.agent_files_on_disk(parent) == frozenset({"a1"})


def test_a_missing_folder_is_an_empty_set_and_an_unreadable_one_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert shadow_agent_files.agent_files_on_disk(tmp_path / "none.jsonl") == frozenset()
    parent = _parent(tmp_path, {})

    def boom(_path: Any) -> Any:
        raise PermissionError("denied")

    monkeypatch.setattr(os, "listdir", boom)
    assert shadow_agent_files.agent_files_on_disk(parent) is None


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: Dict[str, str]) -> Dict[str, Any]:
    parent = _parent(tmp_path, files)
    size = parent.stat().st_size
    thread = {"kind": "agent", "task_id": "toolu_a", "tool_use_id": "toolu_a", "status": "completed", "end_off": 15, "start_off": 10,
              "agent_id": "a1", "parked": False, "file_key": "main"}
    monkeypatch.setattr(index_read, "file_progress", lambda _sd, _conv: {"main": size})
    monkeypatch.setattr(index_read, "thread_rows", lambda *_a, **_k: {"threads": [thread]})
    shadows = support.shadows(tmp_path)
    old = SimpleNamespace(state="ok", subagents=[], as_of=None, counts=SimpleNamespace(total=0, listed=0))
    sub._compare_at_rest(shadows, CONV, parent, old, tmp_path, sub.Snapshot(size, ()))
    return shadows.snapshot()["days"][0]["consumers"][sub.CONSUMER]


def test_the_listing_reaches_the_comparison(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day = _run(tmp_path, monkeypatch, {})
    assert day["known"] == {sub.BUG_FILE_MISSING: 1} and day["classes"] == {rs.CLASS_KNOWN: 1}


def test_a_present_file_keeps_the_difference_real_through_the_wiring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(tmp_path, monkeypatch, {"agent-a1.jsonl": ""})["classes"] == {rs.CLASS_REAL: 1}
