
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator, Optional, Tuple

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import install_kind
from src.core.codex_helpers.install_kind import Install

Fingerprint = Tuple[Optional[str], Tuple[Tuple[str, int, int, int], ...]]


def _moment(path: Path) -> float:
    try:
        seen = os.lstat(path)
    except OSError:
        return 0.0
    return max(seen.st_ctime, seen.st_mtime)


def fingerprint(info: Install) -> Fingerprint:
    files = []
    if info.package_root is not None:
        files += [info.package_root / "package.json", info.package_root / "bin" / K.NPM_ENTRY_FILE]
    if info.native_dir is not None:
        files += [info.native_dir / name for name in K.HELPER_NAMES]
    seen = []
    for path in files:
        try:
            found = os.stat(path)
        except OSError:
            continue
        seen.append((str(path), found.st_ino, found.st_mtime_ns, found.st_size))
    return install_kind.package_version(info), tuple(seen)


def npm_sibling(package_root: Path, now: float) -> Optional[Path]:
    for path in sorted(package_root.parent.glob(K.NPM_SIBLING_GLOB)):
        if now - _moment(path) < K.NPM_SIBLING_SECONDS:
            return path
    return None


def _tree(package_root: Path) -> Iterator[Path]:
    yield package_root.parent.parent
    yield package_root.parent
    for base in (package_root, *package_root.parent.glob(K.NPM_PACKAGE_DIR + "-*")):
        yield base
        for root, dirs, files in os.walk(base):
            yield from (Path(root) / name for name in (*dirs, *files))


def in_motion(package_root: Path, now: float, *, own_npm_gone: bool = False) -> Optional[str]:
    sibling = None if own_npm_gone else npm_sibling(package_root, now)
    if sibling is not None:
        return f"npm set {sibling.name} aside"
    age = now - max((_moment(path) for path in _tree(package_root)), default=0.0)
    return f"changed {int(age)} s ago" if 0 <= age < K.NPM_QUIET_SECONDS else None
