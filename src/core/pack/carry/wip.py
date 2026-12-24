
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from typing import Dict, List, Optional, Set

import structlog

from src.core.pack.transport import bundles, hardened, repo_guard

logger = structlog.get_logger()

WIP_NS = "refs/carnivore-wip"
_IDENT = {"GIT_AUTHOR_NAME": "carnivore", "GIT_AUTHOR_EMAIL": "carnivore@localhost",
          "GIT_COMMITTER_NAME": "carnivore", "GIT_COMMITTER_EMAIL": "carnivore@localhost"}
_RAW = ("-c", "core.autocrlf=false", "-c", "core.safecrlf=false")


class WipError(Exception):

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


def ref_name(op_id: str, rel: str) -> str:
    return f"{WIP_NS}/{op_id}/{hashlib.sha1(rel.encode()).hexdigest()[:12]}"


def _git(repo: str, *args: str, env=None, air_gap: bool = False, timeout: float = 300.0, stdin: Optional[bytes] = None,
         raw: bool = False):
    return hardened.run(repo, *_RAW, *args, air_gap=air_gap, extra=env, timeout=timeout, stdin=stdin, raw=raw)


def _out(done) -> str:
    return done.stdout.decode("utf-8", "replace").strip()


def is_dirty(repo: str, *, tracked_only: bool, air_gap: bool = False) -> bool:
    args = ("status", "--porcelain", "--untracked-files=no") if tracked_only else ("status", "--porcelain")
    done = _git(repo, *args, air_gap=air_gap)
    return done.returncode != 0 or bool(_out(done))


def _under(repo: str, paths: List[bytes], names: Set[str], air_gap: bool, env=None) -> List[bytes]:
    if not (paths and names):
        return []
    done = _git(repo, "check-attr", "-z", "--stdin", "filter", stdin=b"".join(p + b"\0" for p in paths), env=env, air_gap=air_gap)
    if done.returncode != 0:
        raise WipError("wip_failed", "git could not read the folder's attributes")
    fields = done.stdout.split(b"\0")
    return [path for path, value in zip(fields[::3], fields[2::3]) if os.fsdecode(value) in names]


def _as_on_disk(repo: str, air_gap: bool, env=None) -> List[bytes]:
    listed = _git(repo, "ls-files", "-s", "-z", env=env, air_gap=air_gap)
    if listed.returncode != 0:
        raise WipError("wip_failed", "git could not list the folder's files")
    files = [rec for rec in listed.stdout.split(b"\0") if rec.startswith((b"100644", b"100755"))]
    return _under(repo, [rec.split(b"\t", 1)[1] for rec in files], {"lfs"}, air_gap, env)


def _keep_bytes(repo: str, env, air_gap: bool) -> bool:
    modes: Dict[bytes, bytes] = {}
    for path in _as_on_disk(repo, air_gap, env):
        full = os.path.join(os.fsencode(repo), path)
        if os.path.isfile(full) and not os.path.islink(full):
            modes[path] = b"100755" if os.access(full, os.X_OK) else b"100644"
    paths, lines = list(modes), []
    for at in range(0, len(paths), 200):
        chunk = paths[at:at + 200]
        done = _git(repo, "hash-object", "-w", "--no-filters", "--", *(os.fsdecode(p) for p in chunk), air_gap=air_gap, timeout=600.0)
        shas = done.stdout.split()
        if done.returncode != 0 or len(shas) != len(chunk):
            return False
        lines += [b"%s %s\t%s\0" % (modes[path], sha, path) for path, sha in zip(chunk, shas)]
    return not lines or _git(repo, "update-index", "-z", "--index-info", env=env, stdin=b"".join(lines), air_gap=air_gap).returncode == 0


def _refuse_unsealed(repo: str, head: str, work: str, air_gap: bool) -> None:
    if hardened.lands_encrypted(repo, head, work, air_gap=air_gap):
        raise WipError("wip_failed", "this folder has uncommitted changes in files its own settings encrypt, and Carnivore does not run a "
                                     "folder's own programs. commit them there (or, when nothing is changed, run git status there once), then send again")


def _trees(repo: str, air_gap: bool) -> Dict[str, str]:
    index = _out(_git(repo, "rev-parse", "--path-format=absolute", "--git-path", "index", air_gap=air_gap))
    scratch = tempfile.mkdtemp(prefix="carry-wip-")
    try:
        tmp_index = os.path.join(scratch, "index")
        if os.path.isfile(index):
            shutil.copyfile(index, tmp_index)
        env = {"GIT_INDEX_FILE": tmp_index, **_IDENT}
        staged = _git(repo, "write-tree", env=env, air_gap=air_gap)
        added = _git(repo, "add", "-A", env=env, air_gap=air_gap) if staged.returncode == 0 else staged
        kept = added.returncode == 0 and _keep_bytes(repo, env, air_gap)
        tree = _git(repo, "write-tree", env=env, air_gap=air_gap) if kept else added
        if not kept or tree.returncode != 0:
            logger.warning("pack_carry_wip_failed", step="trees", stderr_bytes=len(tree.stderr))
            raise WipError("wip_failed", "git could not read the uncommitted work (unmerged paths?)")
        return {"index": _out(staged), "work": _out(tree)}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def capture(repo: str, ref: str, *, air_gap: bool = False) -> Optional[Dict[str, str]]:
    dirty = is_dirty(repo, tracked_only=False, air_gap=air_gap)
    if not dirty and not _as_on_disk(repo, air_gap):
        return None
    head = _out(_git(repo, "rev-parse", "-q", "--verify", "HEAD", air_gap=air_gap))
    parents = ["-p", head] if head else []
    trees = _trees(repo, air_gap)
    if not dirty and head and trees["work"] == _out(_git(repo, "rev-parse", f"{head}^{{tree}}", air_gap=air_gap)):
        return None
    _refuse_unsealed(repo, head, trees["work"], air_gap)
    env = _IDENT
    made = _git(repo, "commit-tree", trees["index"], *parents, "-m", "carnivore wip index", env=env, air_gap=air_gap)
    wip = _git(repo, "commit-tree", trees["work"], *parents, "-p", _out(made), "-m", "carnivore wip", env=env, air_gap=air_gap) if made.returncode == 0 else made
    if wip.returncode != 0 or _git(repo, "update-ref", ref, _out(wip), air_gap=air_gap).returncode != 0:
        raise WipError("wip_failed", "git could not commit the uncommitted work")
    return {"wip": _out(wip), "index": _out(made)}


def drop(repo: str, ref: str, *, air_gap: bool = False) -> None:
    _git(repo, "update-ref", "-d", ref, air_gap=air_gap)


def restored(repo: str, wip: str, index: str, *, air_gap: bool = False) -> bool:
    try:
        trees = _trees(repo, air_gap)
    except WipError:
        return False
    want = {k: _out(_git(repo, "rev-parse", f"{c}^{{tree}}", air_gap=air_gap)) for k, c in (("index", index), ("work", wip))}
    return trees == want


def restore(repo: str, head: str, wip: str, index: str, *, air_gap: bool = False) -> None:
    why = repo_guard.tree_refusal(repo, wip, air_gap=air_gap)
    if why:
        raise WipError("bare_repo_layout", why)
    added = _out(_git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=A", head, f"{wip}^{{tree}}", air_gap=air_gap)) if head else ""
    if any(os.path.lexists(os.path.join(repo, name)) for name in added.splitlines()):
        raise WipError("wip_conflict", "a file here is in the way of the uncommitted work that was sent")
    if head and bundles.deletes_a_checkout(repo, head, f"{wip}^{{tree}}", air_gap=air_gap):
        raise WipError("wip_conflict", "a submodule folder here would be deleted; run git submodule deinit on it or move it aside, then send again")
    if hardened.lands_encrypted(repo, head, f"{wip}^{{tree}}", air_gap=air_gap):
        raise WipError("wip_failed", "the uncommitted work changes files this folder's own settings encrypt, and Carnivore does not run a "
                                     "folder's own programs. commit them on the other computer, then send again")
    _git(repo, "update-index", "-q", "--refresh", air_gap=air_gap)
    moved = _git(repo, "read-tree", "-m", "-u", head, f"{wip}^{{tree}}", air_gap=air_gap)
    if moved.returncode != 0:
        logger.warning("pack_carry_wip_conflict", stderr_bytes=len(moved.stderr))
        raise WipError("wip_conflict", "a file here is in the way of the uncommitted work that was sent")
    if _git(repo, "read-tree", f"{index}^{{tree}}", air_gap=air_gap).returncode != 0:
        raise WipError("wip_failed", "git could not put the staged state back")


def applied_ref(sender: str, rel: str) -> str:
    return f"refs/carnivore/{sender}/wip-applied/{hashlib.sha1(rel.encode()).hexdigest()[:12]}"


def mark_applied(repo: str, ref: str, wip: str, *, air_gap: bool = False) -> None:
    _git(repo, "update-ref", ref, wip, air_gap=air_gap)


def undo_applied(repo: str, ref: str, *, air_gap: bool = False) -> bool:
    prev = _out(_git(repo, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", air_gap=air_gap))
    if not prev:
        return False
    index, head = (_out(_git(repo, "rev-parse", "-q", "--verify", f"{prev}^{n}", air_gap=air_gap)) for n in (2, 1))
    if not (index and head) or _out(_git(repo, "rev-parse", "-q", "--verify", "HEAD", air_gap=air_gap)) != head or not restored(repo, prev, index, air_gap=air_gap):
        return False
    done = _git(repo, "read-tree", f"{prev}^{{tree}}", air_gap=air_gap)
    _git(repo, "update-index", "-q", "--refresh", air_gap=air_gap, raw=True)
    done = _git(repo, "read-tree", "-m", "-u", f"{prev}^{{tree}}", head, air_gap=air_gap, raw=True) if done.returncode == 0 else done
    if done.returncode != 0:
        raise WipError("wip_failed", "git could not take back the work an earlier attempt left here")
    _git(repo, "update-ref", "-d", ref, air_gap=air_gap)
    return True
