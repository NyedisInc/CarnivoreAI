
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import structlog

from src.core.pack.jobs import gitio, guards, snapshot
from src.core.pack.jobs.types import JobError, LandResult
from src.core.pack.transport import repo_guard

log = structlog.get_logger()
Entry = Tuple[str, str]
_SHA = re.compile(r"^[0-9a-f]{40,64}$")


def _parse(raw: bytes) -> Dict[str, Tuple[str, Optional[Entry], Optional[Entry]]]:
    parts = raw.split(b"\0")
    found: Dict[str, Tuple[str, Optional[Entry], Optional[Entry]]] = {}
    for i in range(0, len(parts) - 1, 2):
        meta = parts[i].decode().lstrip(":").split()
        path = parts[i + 1].decode("utf-8", "surrogateescape")
        omode, nmode, osha, nsha, status = meta[0], meta[1], meta[2], meta[3], meta[4][0]
        found[path] = (status, None if status == "A" else (omode, osha), None if status == "D" else (nmode, nsha))
    return found


def _safe(rel: str, root_real: str) -> str:
    parts = rel.split("/")
    if rel.startswith("/") or any(p in ("", ".", "..") or guards.fold(p) == ".git" or guards.is_dep_name(p) for p in parts):
        raise JobError("unsafe_path", "the result holds a path outside the folder")
    dest = os.path.join(root_real, *parts)
    parent = os.path.realpath(os.path.dirname(dest))
    if parent != root_real and not parent.startswith(root_real + os.sep):
        raise JobError("unsafe_path", "the result path leaves the folder through a link")
    if any(guards.fold(p) == ".git" or guards.is_dep_name(p) for p in os.path.relpath(parent, root_real).split(os.sep)):
        raise JobError("unsafe_path", "the result path reaches a git or dependency folder through a link")
    return dest


def _through_link(root_real: str, rels: Sequence[str]) -> Optional[str]:
    for rel in rels:
        parts = rel.split("/")
        for i in range(1, len(parts)):
            step = "/".join(parts[:i])
            try:
                st = os.lstat(os.path.join(root_real, step))
            except (FileNotFoundError, NotADirectoryError):
                break
            if stat.S_ISLNK(st.st_mode):
                return step
    return None


def _straight(root: str, path: str) -> bool:
    try:
        return _through_link(root, [os.path.relpath(path, root)]) is None
    except OSError:
        return False


def _twins(writes: Sequence[str]) -> Optional[str]:
    seen: Dict[str, Tuple[str, bool]] = {}
    for rel in writes:
        parts = rel.split("/")
        for i in range(1, len(parts) + 1):
            entry = ("/".join(parts[:i]), i < len(parts))
            if seen.setdefault(guards.fold(entry[0]), entry) != entry:
                return entry[0]
    return None


def _stays_inside(side: str, root_real: str, rel: str, blob: str) -> bool:
    target = gitio.run(["cat-file", "blob", blob], git_dir=side).stdout.decode("utf-8", "surrogateescape")
    parts = [p for p in target.split("/") if p not in ("", ".")]
    up = next((i for i, p in enumerate(parts) if p != ".."), len(parts))
    if not target or "\0" in target or target.startswith("/") or up > rel.count("/") \
            or any(p == ".." or guards.fold(p) == ".git" for p in parts[up:]):
        return False
    real = os.path.realpath(os.path.join(root_real, os.path.dirname(rel), target))
    return real == root_real or real.startswith(root_real + os.sep)


def _unlandable(side: str, root_real: str, changes: dict) -> Optional[str]:
    writes = sorted(r for r, (_s, _o, new) in changes.items() if new is not None)
    for rel in writes:
        if guards.LAND_TEMP_MARK in guards.fold(rel):
            return f"the result uses a name kept for landing, read it on the job's ref and copy what you want by hand: {rel}"
    twin = _twins(writes)
    if twin:
        return f"the result holds two names this disk reads as one, rename one on the job's ref and merge it by hand: {twin}"
    for rel in writes:
        mode, blob = changes[rel][2]
        if mode == "120000" and not _stays_inside(side, root_real, rel, blob):
            return f"the result adds a link that leaves the folder, read it on the job's ref and merge the rest by hand: {rel}"
    return None


def _caller_entry(side: str, toplevel: str, rel: str) -> Optional[Entry]:
    path = os.path.join(toplevel, rel)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except NotADirectoryError:
        return ("040000", "")
    if stat.S_ISLNK(st.st_mode):
        body, mode = os.readlink(path).encode("utf-8", "surrogateescape"), "120000"
    elif stat.S_ISREG(st.st_mode):
        with open(path, "rb") as fh:
            body = fh.read()
        mode = "100755" if st.st_mode & 0o111 else "100644"
    else:
        return ("040000", "")
    cp = gitio.run(["hash-object", f"--path={rel}", "--stdin"], git_dir=side, work_tree=toplevel, input=body)
    return (mode, gitio.out(cp))


def _is_stale_output(rel: str, path: str, outputs: Sequence[str], snapshot_at: float) -> bool:
    hit = any(fnmatch.fnmatch(rel, p) or ("/" not in p and fnmatch.fnmatch(os.path.basename(rel), p)) for p in outputs)
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return hit and not stat.S_ISDIR(st.st_mode) and st.st_mtime < snapshot_at


def _clashes(side: str, toplevel: str, changes: dict, outputs: Sequence[str], snapshot_at: float) -> List[str]:
    bad: List[str] = []
    for rel, (_status, snap, result) in changes.items():
        now = _caller_entry(side, toplevel, rel)
        if now == result:
            continue
        if snap is not None:
            if now != snap:
                bad.append(rel)
        elif now is not None and not _is_stale_output(rel, os.path.join(toplevel, rel), outputs, snapshot_at):
            bad.append(rel)
    return sorted(bad)


def _sidecar(dest: str, kind: str) -> str:
    return os.path.join(os.path.dirname(dest), f".{os.path.basename(dest)}{guards.LAND_TEMP_MARK}{kind}")


def _restore_leftovers(toplevel: str, rels: Sequence[str], result: Dict[str, Optional[Entry]], side: str) -> None:
    for rel in rels:
        dest = os.path.join(toplevel, rel)
        tmp, bak = _sidecar(dest, "tmp"), _sidecar(dest, "bak")
        if os.path.lexists(tmp):
            os.unlink(tmp)
        if not os.path.lexists(bak):
            continue
        if not os.path.lexists(dest):
            os.replace(bak, dest)
        elif _caller_entry(side, toplevel, rel) == result.get(rel):
            os.unlink(bak)
        else:
            n = 1
            while os.path.lexists(f"{bak}.{n}"):
                n += 1
            os.replace(bak, f"{bak}.{n}")
            log.warning("jobs_land_backup_kept", path=rel, kept_as=f"{bak}.{n}")


def _apply(toplevel: str, staged: str, writes: List[str], removes: List[str]) -> None:
    made_dirs: List[str] = []
    moved: List[Tuple[str, str]] = []
    fresh: List[str] = []
    tmps: List[Tuple[str, str]] = []
    try:
        for rel in writes:
            dest, src = os.path.join(toplevel, rel), os.path.join(staged, rel)
            if not (_straight(toplevel, dest) and _straight(staged, src)):
                raise OSError(f"a link stands on the way of {rel}")
            parent = os.path.dirname(dest)
            missing = []
            while not os.path.isdir(parent):
                missing.append(parent)
                parent = os.path.dirname(parent)
            for d in reversed(missing):
                os.mkdir(d)
                made_dirs.append(d)
            tmp = _sidecar(dest, "tmp")
            if os.path.lexists(tmp):
                os.unlink(tmp)
            if os.path.islink(src):
                os.symlink(os.readlink(src), tmp)
            else:
                shutil.copy2(src, tmp)
            tmps.append((tmp, dest))
        for rel in removes:
            dest = os.path.join(toplevel, rel)
            if not _straight(toplevel, dest):
                raise OSError(f"a link stands on the way of {rel}")
            if os.path.lexists(dest):
                backup = _sidecar(dest, "bak")
                os.replace(dest, backup)
                moved.append((dest, backup))
        for tmp, dest in tmps:
            if not _straight(toplevel, dest):
                raise OSError("a link appeared on the way of a written file")
            if os.path.lexists(dest):
                backup = _sidecar(dest, "bak")
                os.replace(dest, backup)
                moved.append((dest, backup))
            else:
                fresh.append(dest)
            os.replace(tmp, dest)
    except OSError as exc:
        for path in [tmp for tmp, _dest in tmps] + fresh:
            if _straight(toplevel, path) and os.path.lexists(path):
                os.unlink(path)
        for dest, backup in reversed(moved):
            if not _straight(toplevel, dest):
                log.warning("jobs_land_backup_kept", path=dest, kept_as=backup)
                continue
            if os.path.lexists(dest):
                os.unlink(dest)
            os.replace(backup, dest)
        for d in reversed(made_dirs):
            if _straight(toplevel, d) and os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
        raise JobError("land_failed", "the result could not be written into the folder, nothing was changed") from exc
    for _dest, backup in moved:
        try:
            if _straight(toplevel, backup) and os.path.lexists(backup):
                os.unlink(backup)
        except OSError as exc:
            log.warning("jobs_land_backup_kept", kept_as=backup, error=type(exc).__name__)


def _park(toplevel: str, side: str, job_id: str) -> str:
    ref = f"refs/carnivore/jobs/{job_id}"
    gitio.run(["fetch", "--no-tags", "--no-write-fetch-head", side, f"+refs/heads/result-{job_id}:{ref}"], cwd=toplevel, timeout=600.0)
    return ref


def land(toplevel: str, side_git_dir: str, snapshot_commit: str, result_commit: str, job_id: str, *,
         outputs: Sequence[str] = (), snapshot_at: float, skip: Sequence[str] = ()) -> LandResult:
    if not (_SHA.match(snapshot_commit) and _SHA.match(result_commit)):
        raise JobError("bad_commit", "the result is not named by a full commit id")
    raw = gitio.run(["diff-tree", "-r", "--no-renames", "-z", snapshot_commit, result_commit], git_dir=side_git_dir).stdout
    changes = _parse(raw)
    names, parents = snapshot.blocked_names(skip)
    dropped = sorted(r for r in changes if guards.fold(r) in names or guards.fold(r) in parents)
    changes = {r: c for r, c in changes.items() if r not in dropped}
    root_real = os.path.realpath(toplevel)
    linked = snapshot.harness_link(root_real, skip) if skip else None
    if linked:
        clashes, too_big = [f"{linked} is a link on this computer now, so the result is parked"], None
    else:
        for rel in changes:
            _safe(rel, root_real)
        through = _through_link(root_real, sorted(changes))
        if through:
            refused = f"the result writes through a link on this computer: {through}"
        else:
            if skip:
                held = {r for r in changes if snapshot.is_harness_file(r)}
                dropped = sorted({*dropped, *held})
                changes = {r: c for r, c in changes.items() if r not in held}
            refused = _unlandable(side_git_dir, root_real, changes)
        if refused:
            clashes, too_big = [refused], None
        else:
            _restore_leftovers(root_real, sorted(changes), {r: new for r, (_s, _o, new) in changes.items()}, side_git_dir)
            clashes = _clashes(side_git_dir, toplevel, changes, outputs, snapshot_at)
            too_big = None if clashes else guards.oversize(
                ((r, o[1] if o else None, n[1] if n else None) for r, (_s, o, n) in changes.items()), git_dir=side_git_dir)
    if too_big:
        log.warning("jobs_land_too_large", job_id=job_id, why=too_big)
        clashes = [too_big]
    bare = [] if clashes else repo_guard.bare_folders(repo_guard.with_siblings(root_real, [r for r, c in changes.items() if c[2] is not None]))
    if bare:
        clashes = [repo_guard.refusal(bare[0])]
    if clashes:
        log.info("jobs_land_clash", job_id=job_id, clashes=len(clashes))
        return LandResult(clashes=clashes, ref=_park(toplevel, side_git_dir, job_id), dropped=dropped)
    ref = _park(toplevel, side_git_dir, job_id) if dropped else None
    writes = sorted(r for r, (_s, _o, new) in changes.items() if new is not None)
    removes = sorted(r for r, (_s, _o, new) in changes.items() if new is None)
    with tempfile.TemporaryDirectory(prefix="carn-land-") as scratch:
        index = os.path.join(scratch, "index")
        staged = os.path.join(scratch, "tree") + os.sep
        env = {"GIT_INDEX_FILE": index}
        gitio.run(["read-tree", result_commit], git_dir=side_git_dir, work_tree=toplevel, env=env)
        if writes:
            gitio.run(["checkout-index", "-f", "-z", f"--prefix={staged}", "--stdin"], git_dir=side_git_dir, work_tree=toplevel,
                      env=env, input=b"".join(w.encode("utf-8", "surrogateescape") + b"\0" for w in writes))
        _apply(root_real, staged, writes, removes)
    log.info("jobs_landed", job_id=job_id, applied=len(writes), deleted=len(removes))
    return LandResult(applied=writes, deleted=removes, dropped=dropped, ref=ref)
