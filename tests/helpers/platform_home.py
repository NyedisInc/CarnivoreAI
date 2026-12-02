from __future__ import annotations

import sys
from pathlib import Path

import pytest


def data_root_under(home: Path) -> Path:
    return home / "Library" / "Application Support" if sys.platform == "darwin" else home / ".local" / "share"


def log_root_under(home: Path) -> Path:
    return home / "Library" / "Logs" if sys.platform == "darwin" else home / ".local" / "state"


@pytest.fixture
def no_xdg(monkeypatch):
    for var in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(var, raising=False)
