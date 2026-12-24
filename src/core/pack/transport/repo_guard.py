
from __future__ import annotations

import os
import unicodedata
from typing import Dict, Iterable, List, Optional, Tuple

from src.core.pack.transport import hardened


def norm_component(part: str) -> str:
    seen = "".join(c for c in part if unicodedata.category(c) != "Cf")
    return unicodedata.normalize("NFC", seen).casefold().rstrip(". ")


def norm_path(path: str) -> str:
    return "/".join(norm_component(p) for p in path.split("/") if p not in ("", "."))


def git_control(path: str) -> bool:
    return ".git" in norm_path(path).split("/")


def bare_folders(names: Iterable[str]) -> List[str]:
    found: Dict[Tuple[str, ...], Dict[str, bool]] = {}
    shown: Dict[Tuple[str, ...], str] = {}
    for name in names:
        raw = [p for p in name.split("/") if p not in ("", ".")]
        parts = tuple(norm_component(p) for p in raw)
        for i, part in enumerate(parts):
            entries = found.setdefault(parts[:i], {})
            shown.setdefault(parts[:i], "/".join(raw[:i]) or ".")
            entries[part] = entries.get(part, False) or (i == len(parts) - 1 and not name.endswith("/"))
    return [shown[folder] for folder, entries in found.items()
            if entries.get("head") and ("commondir" in entries or ("objects" in entries and "refs" in entries))]


def with_siblings(root: str, names: Iterable[str]) -> List[str]:
    out = list(names)
    folders = {""}
    for name in out:
        parts = [p for p in name.split("/") if p not in ("", ".")]
        folders.update("/".join(parts[:i]) for i in range(1, len(parts)))
    for folder in folders:
        try:
            with os.scandir(os.path.join(root, folder)) as entries:
                out += [f"{folder}/{e.name}{'/' if e.is_dir(follow_symlinks=False) else ''}" for e in entries]
        except (FileNotFoundError, NotADirectoryError):
            continue
    return out


def refusal(folder: str) -> str:
    return (f"the folder {folder[:200]} is laid out as a bare git repository (HEAD, objects, refs), which this computer does not "
            "accept from elsewhere; move or delete that folder on the sending computer, then try again")


def completes_bare(folder: str) -> Optional[str]:
    top = os.path.abspath(folder)
    if os.path.lexists(top):
        return None
    while not os.path.lexists(os.path.dirname(top)):
        top = os.path.dirname(top)
    parent, name = os.path.split(top)
    try:
        found = bare_folders(with_siblings(parent, [name + "/"]))
    except OSError:
        return "this computer could not list the folder the new one would go in, so it was not made"
    return refusal(os.path.basename(parent)) if found else None


def tree_refusal(repo: str, rev: str, *, air_gap: bool, dest: Optional[str] = None) -> Optional[str]:
    done = hardened.run(repo, "ls-tree", "-r", "-z", "--name-only", "--full-tree", rev, air_gap=air_gap)
    if done.returncode != 0:
        return "git could not list what was sent, so it was not checked out"
    names = [n for n in done.stdout.decode("utf-8", "surrogateescape").split("\0") if n]
    found = bare_folders(with_siblings(dest or repo, names))
    return refusal(found[0]) if found else None
