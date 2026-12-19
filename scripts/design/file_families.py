from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Callable
from typing import NamedTuple, Optional

FAMILIES_JSON = "scripts/design/file_families.json"

Reader = Callable[[str], Optional[str]]


class FamilyError(Exception):
    pass


class Family(NamedTuple):

    key: str
    replaces: tuple[str, ...]
    members: tuple[str, ...]


def _strings(value: object, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise FamilyError(f"{FAMILIES_JSON}: {what} must be a list of strings, got {value!r}")
    return value


def _path(path: str, what: str) -> str:
    if not path or path.startswith("/") or any(part in ("", ".", "..") for part in path.split("/")):
        raise FamilyError(f"{FAMILIES_JSON}: {what} {path!r} must be a relative path with no '..', '.' or empty part")
    return path


def _members(read: Reader, fixture: object, folder: object) -> tuple[str, ...]:
    if not isinstance(folder, str) or not folder.strip("/"):
        raise FamilyError(f"{FAMILIES_JSON}: every family needs a non-empty dir, got {folder!r}")
    if not isinstance(fixture, str):
        raise FamilyError(f"{FAMILIES_JSON}: members must name a fixture path, got {fixture!r}")
    text = read(_path(fixture, "members fixture"))
    if text is None:
        raise FamilyError(f"{FAMILIES_JSON} names members fixture {fixture}, which does not exist")
    try:
        names = json.loads(text)["files"]
    except (ValueError, KeyError, TypeError) as exc:
        raise FamilyError(f"{fixture} is not a readable members list: {exc}") from exc
    base = _path(folder.strip("/"), "dir")
    return tuple(_path(posixpath.join(base, name), "member") for name in _strings(names, f"{fixture} files"))


def declared(read: Reader) -> list[Family]:
    text = read(FAMILIES_JSON)
    if text is None:
        return []
    try:
        entries = json.loads(text)["families"]
    except (ValueError, KeyError, TypeError) as exc:
        raise FamilyError(f"{FAMILIES_JSON} is not a readable families list: {exc}") from exc
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise FamilyError(f"{FAMILIES_JSON}: families must be a list of objects")
    families: list[Family] = []
    owner: dict[str, str] = {}
    for entry in entries:
        replaces = tuple(_path(p, "replaced path") for p in _strings(entry.get("replaces"), "replaces"))
        if len(replaces) != 1:
            raise FamilyError(f"{FAMILIES_JSON}: every family replaces exactly one path, got {list(replaces)!r}")
        family = Family(replaces[0], replaces, _members(read, entry.get("members"), entry.get("dir")))
        for path in (*family.replaces, *family.members):
            if owner.setdefault(path, family.key) != family.key or (path in family.members and path in family.replaces):
                raise FamilyError(f"{FAMILIES_JSON}: {path} is claimed twice")
        families.append(family)
    return families


def check_tree(families: list[Family], read: Reader) -> None:
    for family in families:
        for path in family.members:
            if read(path) is None:
                raise FamilyError(f"{FAMILIES_JSON}: member {path} of family {family.key} does not exist at the range tip")
        for path in family.replaces:
            if read(path) is not None:
                raise FamilyError(f"{FAMILIES_JSON}: replaced path {path} of family {family.key} still exists at the range tip")


def path_of(key: str, file_segment: dict[str, int], row_key: re.Pattern[str]) -> str | None:
    row = row_key.match(key)
    if row:
        return row.group("row")
    parts = key.split(":")
    index = file_segment.get(parts[0])
    return parts[index] if index is not None and len(parts) > index else None


def splitting(families: list[Family], before: dict[str, int], after: dict[str, int], file_segment: dict[str, int],
              row_key: re.Pattern[str]) -> dict[str, str]:
    held = {path_of(key, file_segment, row_key) for key in before}
    kept = {path_of(key, file_segment, row_key) for key in after}
    family_of: dict[str, str] = {}
    for family in families:
        if all(p in held and p not in kept for p in family.replaces) and not any(m in held for m in family.members):
            family_of.update({path: family.key for path in (*family.replaces, *family.members)})
    return family_of


def fold(values: dict[str, int], family_of: dict[str, str], file_segment: dict[str, int], row_key: re.Pattern[str]) -> dict[str, int]:
    if not family_of:
        return values
    folded: dict[str, int] = {}
    touched: dict[str, tuple[int, set[str]]] = {}
    for key, count in values.items():
        row = row_key.match(key)
        if row and row.group("row") in family_of:
            target = family_of[row.group("row")]
            key = f"{row.group('head')}[{target}]"
            rows, targets = touched.setdefault(row.group("head"), (0, set()))
            touched[row.group("head")] = (rows + 1, targets | {target})
        elif not row:
            parts = key.split(":")
            index = file_segment.get(parts[0])
            if index is not None and len(parts) > index and parts[index] in family_of:
                parts[index] = family_of[parts[index]]
                key = ":".join(parts)
        folded[key] = folded.get(key, 0) + count
    for head, (rows, targets) in touched.items():
        entries = f"{head}#entries"
        if entries in folded:
            folded[entries] -= rows - len(targets)
    return folded


def _carried(read_end: Reader, before: dict[str, int], moves: dict[str, str],
             carry: Callable[[dict[str, int], dict[str, str]], dict[str, int]]) -> tuple[list[Family], dict[str, int]]:
    families = declared(read_end)
    check_tree(families, read_end)
    replaced = {path for family in families for path in family.replaces}
    return families, carry(before, {old: new for old, new in moves.items() if old not in replaced})


def splits(read_end: Reader, before: dict[str, int], after: dict[str, int], moves: dict[str, str],
           carry: Callable[[dict[str, int], dict[str, str]], dict[str, int]], file_segment: dict[str, int],
           row_key: re.Pattern[str]) -> frozenset[str]:
    families, before = _carried(read_end, before, moves, carry)
    return frozenset(splitting(families, before, after, file_segment, row_key).values())


def split_commits(commits: list[str], splits_of: Callable[[str], frozenset[str]]) -> list[tuple[str, frozenset[str]]]:
    found: list[tuple[str, frozenset[str]]] = []
    by_key: dict[str, str] = {}
    for sha in commits:
        keys = splits_of(sha)
        for key in keys:
            if key in by_key:
                raise FamilyError(f"family {key} is split by two commits in one range ({by_key[key][:9]} and {sha[:9]}); "
                                  "judge them in separate ranges")
            by_key[key] = sha
        if keys:
            found.append((sha, keys))
    return found


class Segment(NamedTuple):

    begin: str
    end: str
    keys: frozenset[str]
    split: str | None = None


def segments(start: str, tip: str, found: list[tuple[str, frozenset[str]]],
             is_ancestor: Callable[[str, str], bool], git: Callable[..., str]) -> list[Segment]:
    pieces: list[Segment] = []
    edge = start
    for sha, keys in found:
        if not is_ancestor(edge, sha):
            if edge != start:
                raise FamilyError(f"split commits {edge[:9]} and {sha[:9]} are not on one line of history; judge them in separate ranges")
            bases = git("merge-base", "--all", edge, sha).split()
            merges = git("rev-list", "--merges", "--topo-order", "--reverse", "--ancestry-path", f"{sha}..{tip}").split()
            landing = next((m for m in merges if is_ancestor(edge, m)), None)
            if len(bases) != 1 or landing is None:
                raise FamilyError(f"no unique branch point and landing for split {sha[:9]} from {edge[:9]}")
            pieces.append(Segment(edge, landing, keys, sha))
            edge = bases[0]
        pieces.append(Segment(edge, sha, keys, sha))
        edge = sha
    return pieces + ([Segment(edge, tip, frozenset())] if edge != tip else [])


def fold_pair(read_end: Reader, before: dict[str, int], after: dict[str, int], moves: dict[str, str],
              carry: Callable[[dict[str, int], dict[str, str]], dict[str, int]], file_segment: dict[str, int],
              row_key: re.Pattern[str], only: frozenset[str] | None = None) -> tuple[dict[str, int], dict[str, int]]:
    families, before = _carried(read_end, before, moves, carry)
    family_of = {path: key for path, key in splitting(families, before, after, file_segment, row_key).items()
                 if only is None or key in only}
    return fold(before, family_of, file_segment, row_key), fold(after, family_of, file_segment, row_key)
