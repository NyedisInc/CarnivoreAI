
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.core.attention_history import store as store_module
from src.core.attention_history.store import DB_NAME, AttentionHistoryStore


def test_a_new_file_on_a_reused_inode_is_recorded_into(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / DB_NAME
    path.touch()
    monkeypatch.setattr(store_module, "_INITIALIZED_DBS", {(str(path.resolve()), os.stat(path).st_ino)})
    store = AttentionHistoryStore(path)
    assert store.record("u1", "question", datetime(2026, 12, 23, tzinfo=timezone.utc)) is True
    assert store_module.has_events(path, "u1") is True
