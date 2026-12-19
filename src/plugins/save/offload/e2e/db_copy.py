
from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import List

from src.plugins.sdk.offloaded_marker import MARKER_FILE
from src.plugins.save.offload.e2e import model as M

APP_DB = "carnivore.db"
CACHE_DB = "deepsearch.db"
INTEGRITY, QUICK = "integrity_check", "quick_check"


class CopyFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class CopyResult:

    folder: Path
    lines: List[M.Line]


def online_copy(source: Path, dest: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(str(source))
    dest.parent.mkdir(parents=True, exist_ok=True)
    from src.plugins.sdk.safe_io import READONLY_TIMEOUT_LONG_S, connect_readonly

    try:
        with closing(connect_readonly(source, timeout=READONLY_TIMEOUT_LONG_S)) as src, closing(sqlite3.connect(dest)) as out:
            src.backup(out)
    except sqlite3.Error as exc:
        raise CopyFailed(f"{type(exc).__name__}: {exc}") from exc


def check_copy(path: Path, pragma: str, check: str) -> M.Line:
    from src.plugins.sdk.safe_io import connect_readonly

    try:
        with closing(connect_readonly(path)) as conn:
            rows = [str(r[0]) for r in conn.execute(f"PRAGMA {pragma}").fetchall()]
    except sqlite3.DatabaseError as exc:
        return M.line(M.INSTALL, check, M.FAIL, f"{pragma} could not run on the copy: {exc}")
    if rows == ["ok"]:
        return M.line(M.INSTALL, check, M.PASS, f"{pragma} ok on the copy")
    return M.line(M.INSTALL, check, M.FAIL, f"{pragma}: {rows[0] if rows else 'no answer'} ({len(rows)} line(s))")


def _copy_and_check(source: Path, dest: Path, pragma: str, check: str) -> M.Line:
    try:
        online_copy(source, dest)
    except FileNotFoundError:
        return M.line(M.INSTALL, check, M.UNKNOWN, f"{source.name} is not in the state folder")
    except CopyFailed as exc:
        return M.line(M.INSTALL, check, M.FAIL, f"the online copy of {source.name} failed: {exc}")
    return check_copy(dest, pragma, check)


def check_existing(folder: Path) -> CopyResult:
    lines = []
    for name, pragma, check in ((APP_DB, INTEGRITY, M.CHECK_DATABASE), (CACHE_DB, QUICK, M.CHECK_SEARCH_INDEX)):
        path = folder / name
        lines.append(check_copy(path, pragma, check) if path.is_file() else M.line(M.INSTALL, check, M.UNKNOWN, f"no copy of {name} to reuse"))
    return CopyResult(folder, lines)


def copy_state(state_dir: Path, folder: Path) -> CopyResult:
    folder.mkdir(parents=True, exist_ok=True)
    lines = [_copy_and_check(state_dir / APP_DB, folder / APP_DB, INTEGRITY, M.CHECK_DATABASE),
             _copy_and_check(state_dir / CACHE_DB, folder / CACHE_DB, QUICK, M.CHECK_SEARCH_INDEX)]
    marker = state_dir / MARKER_FILE
    if marker.is_file():
        shutil.copyfile(marker, folder / MARKER_FILE)
    return CopyResult(folder, lines)
