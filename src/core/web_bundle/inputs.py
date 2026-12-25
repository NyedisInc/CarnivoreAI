from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import Iterable, Iterator, Optional

INPUT_DIRS = ("web", "client/js", "client/css", "client/vendor", "docs/user-guide", "tests/fixtures/notify_cards")
SERVER_DIR = "src"
INPUT_FILES = ("src/core/resource_push/topics.py", ".gitignore")
SKIPPED_FOLDERS = ("node_modules", "__pycache__", ".")
SKIPPED_FILES = (".DS_Store",)
DIST = "client/dist"
STAMP = "inputs.sha256"
PENDING = "web/node_modules/.web-bundle-inputs"

FRESH, STALE, NO_SOURCES = "fresh", "stale", "no-sources"
HOW_TO_BUILD = "cd web && npm ci && npm run build"


def _walk(root: Path, top: str) -> Iterator[Path]:
    for folder, dirs, files in os.walk(root / top):
        dirs[:] = [d for d in dirs if not d.startswith(SKIPPED_FOLDERS)]
        for name in [*files, *(d for d in dirs if os.path.islink(os.path.join(folder, d)))]:
            if name not in SKIPPED_FILES and not (top == SERVER_DIR and name.endswith((".py", ".pyc"))):
                yield Path(folder, name)


def is_input(path: str) -> bool:
    listed = path in INPUT_FILES or any(path == top or path.startswith(f"{top}/") for top in INPUT_DIRS)
    return listed or (path.startswith(f"{SERVER_DIR}/") and not path.endswith(".py"))


def _fold(root: Path, paths: Iterable[Path]) -> str:
    whole = hashlib.sha256()
    for rel, path in sorted((p.relative_to(root).as_posix(), p) for p in paths):
        data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
        whole.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
    return whole.hexdigest()


def digest(root: Path) -> str:
    paths = [p for top in (*INPUT_DIRS, SERVER_DIR) for p in _walk(root, top)]
    return _fold(root, paths + [root / f for f in INPUT_FILES if (root / f).is_file()])


def _built(dist: Path) -> str:
    return _fold(dist, [p for p in dist.rglob("*") if p.is_file() and p.name != STAMP and not p.name.startswith(".")])


def recorded(dist: Path) -> Optional[str]:
    try:
        sources, files = (dist / STAMP).read_text(encoding="ascii").split()
    except (OSError, ValueError):
        return None
    return sources if (dist / "app.js").is_file() and (dist / "app.css").is_file() and files == _built(dist) else None


def record(root: Path, sources: str) -> None:
    (root / DIST / STAMP).write_text(f"{sources}\n{_built(root / DIST)}\n", encoding="ascii")


def state(root: Path, dist: Optional[Path] = None) -> str:
    if not (root / "web/package.json").is_file():
        return NO_SOURCES
    have = recorded(dist or root / DIST)
    return FRESH if have is not None and have == digest(root) else STALE


def begin(root: Path) -> None:
    (root / DIST / STAMP).unlink(missing_ok=True)
    (root / PENDING).write_text(digest(root) + "\n", encoding="ascii")


def finish(root: Path) -> bool:
    pending = root / PENDING
    before = pending.read_text(encoding="ascii").strip()
    pending.unlink()
    if before != digest(root):
        return False
    record(root, before)
    return recorded(root / DIST) == before


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[3]
    dist = Path(argv[2]) if len(argv) > 2 else root / DIST
    verb = argv[0] if argv else ""
    try:
        if verb == "digest":
            print(digest(root))
            return 0
        if verb == "check":
            answer = state(root, dist)
            print(f"{answer}: {dist}" + (f" is older than its sources; build it with: {HOW_TO_BUILD}" if answer == STALE else ""))
            return 1 if answer == STALE else 0
        if verb == "begin":
            begin(root)
            return 0
        if verb == "finish":
            if finish(root):
                return 0
            print("the front end sources changed while it was being built, or the build is incomplete; build again", file=sys.stderr)
            return 1
    except OSError as exc:
        print(f"could not read the front end sources: {exc}", file=sys.stderr)
        return 2
    print("usage: inputs.py check|digest|begin|finish [repo root] [check: another folder of built files]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
