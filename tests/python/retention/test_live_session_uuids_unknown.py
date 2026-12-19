
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src.core.attention import registry_index
from src.core.attention.registry_index import live_session_uuids


def _record(directory: Path, pid: int, session_id: str | None) -> None:
    body = {"pid": pid, "sessionId": session_id, "cwd": "/x", "status": "idle", "kind": "interactive", "tmux": ""}
    (directory / f"{pid}.json").write_text(json.dumps({k: v for k, v in body.items() if v is not None}))


@pytest.fixture(autouse=True)
def alive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry_index, "pid_is_running", lambda pid: True)


def test_a_folder_that_exists_but_cannot_be_listed_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(_directory, files_only=False):
        raise PermissionError("denied")
    monkeypatch.setattr(registry_index, "entry_names", deny)
    assert live_session_uuids(str(tmp_path)) is None


def test_a_missing_folder_is_simply_empty(tmp_path: Path) -> None:
    assert live_session_uuids(str(tmp_path / "nope")) == frozenset()


def test_more_files_than_the_limit_is_unknown(tmp_path: Path) -> None:
    for pid in range(1, 5):
        _record(tmp_path, pid, f"00000000-0000-4000-8000-00000000000{pid}")
    assert live_session_uuids(str(tmp_path), limit=3) is None
    assert live_session_uuids(str(tmp_path), limit=4) is not None


def test_a_live_record_with_no_conversation_id_is_unknown(tmp_path: Path) -> None:
    _record(tmp_path, 7, None)
    assert live_session_uuids(str(tmp_path)) is None
