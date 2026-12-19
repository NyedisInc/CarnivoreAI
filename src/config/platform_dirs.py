
from __future__ import annotations

import os
import sys
import stat
from pathlib import Path


def _xdg(var: str, fallback: tuple[str, ...]) -> Path:
    raw = os.environ.get(var, "")
    if raw and os.path.isabs(raw):
        return Path(raw)
    return Path.home().joinpath(*fallback)


def data_root() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return _xdg("XDG_DATA_HOME", (".local", "share"))


def data_root_for_home(home: Path) -> Path:
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    return home / ".local" / "share"


def log_root() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs"
    return _xdg("XDG_STATE_HOME", (".local", "state"))


def cache_root() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches"
    return _xdg("XDG_CACHE_HOME", (".cache",))


def ensure_private_dir(path: Path) -> None:
    if sys.platform == "darwin":
        return
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) != 0o700:
        path.chmod(0o700)
