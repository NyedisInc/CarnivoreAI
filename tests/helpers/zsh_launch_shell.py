
from __future__ import annotations

import shutil
from typing import Iterator

import pytest

from src.core.launch_profiles import launch_shell

ZSH_PATH = shutil.which("zsh") or "/bin/zsh"


@pytest.fixture
def zsh_launch_shell(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("SHELL", ZSH_PATH)
    monkeypatch.setattr(launch_shell, "_workspace_default_shell", lambda: "")
    monkeypatch.setattr(launch_shell, "_login_shell", lambda: ZSH_PATH)
    monkeypatch.setattr(launch_shell, "_command_word", lambda path: "zsh")
    launch_shell._resolve.cache_clear()
    yield ZSH_PATH
    launch_shell._resolve.cache_clear()
