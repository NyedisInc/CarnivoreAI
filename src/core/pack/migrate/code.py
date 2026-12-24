
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Mapping, Optional

import structlog

from src.core.pack.transport import bundles, gh_helper, github_account, hardened, ladder, repo_guard, tarball

logger = structlog.get_logger()

_OBJECT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class CodeError(Exception):

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


def _git(root: str, *args: str, air_gap: bool = False, timeout: float = 300.0, keep_lfs: bool = False, network: bool = False):
    return bundles._git(root, *args, air_gap=air_gap, timeout=timeout, keep_lfs=keep_lfs, network=network)


def _refuse_bare(root: str, rev: str, *, air_gap: bool) -> None:
    why = repo_guard.tree_refusal(root, rev, air_gap=air_gap)
    if why:
        raise CodeError("bare_repo_layout", why)


def _out(done: subprocess.CompletedProcess) -> str:
    return done.stdout.decode("utf-8", "replace").strip()


def head_pushed(root: str) -> bool:
    done = _git(root, "branch", "-r", "--contains", "HEAD")
    return done.returncode == 0 and bool(_out(done))


def describe(root: str, *, air_gap: bool) -> Dict[str, Any]:
    out: Dict[str, Any] = {"is_repo": False, "has_commits": False, "remote": None, "branch": None, "head": None, "dirty": 0, "pushed": False}
    if not os.path.isdir(root) or not bundles.is_repo(root):
        return out
    out["is_repo"] = True
    head = _git(root, "rev-parse", "--verify", "HEAD", air_gap=air_gap)
    out["has_commits"] = head.returncode == 0
    if out["has_commits"]:
        out["head"] = _out(head)
        branch = _git(root, "symbolic-ref", "--short", "-q", "HEAD", air_gap=air_gap)
        out["branch"] = _out(branch) if branch.returncode == 0 else None
        out["pushed"] = head_pushed(root) if not air_gap else False
    remote = None if air_gap else bundles.origin_url(root)
    out["remote"] = None if remote and ladder.remote_has_userinfo(remote) else remote
    status = _git(root, "status", "--porcelain", air_gap=air_gap)
    out["dirty"] = len([ln for ln in _out(status).splitlines() if ln.strip()]) if status.returncode == 0 else 1
    return out


def tree_stats(root: str) -> Dict[str, int]:
    files = size = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in tarball.EXCLUDE_ANYWHERE and not (dirpath == root and d in (".next", "dist"))]
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path) and not os.path.exists(path):
                continue
            files += 1
            size += os.lstat(path).st_size
    return {"files": files, "bytes": size}


def _is_empty(path: str) -> bool:
    return not os.path.exists(path) or (os.path.isdir(path) and not os.listdir(path))


def checkout_carried(root: str, sender: str, branch: Optional[str], head: str, *, air_gap: bool) -> None:
    if not _OBJECT_ID.fullmatch(head or "") or (branch and (branch.startswith(("-", "refs/")) or _OBJECT_ID.fullmatch(branch) or _git(
            root, "check-ref-format", f"refs/heads/{branch}", air_gap=air_gap).returncode != 0)):
        raise CodeError("checkout_failed", "what was sent is not a plain branch name and commit, so it was not checked out; "
                                           "check the branch out under an ordinary name there, then move again")
    ref = f"refs/carnivore/{sender}/heads/{branch}" if branch else None
    has_head = _git(root, "rev-parse", "--verify", "HEAD", air_gap=air_gap).returncode == 0
    _refuse_bare(root, head if has_head else ref or head, air_gap=air_gap)
    if not has_head:
        done = _git(root, "checkout", "-q", "--no-overwrite-ignore", "-B", branch or "main", ref or head, air_gap=air_gap) if ref else \
            _git(root, "checkout", "-q", "--no-overwrite-ignore", "--detach", head, air_gap=air_gap)
    else:
        status = _git(root, "status", "--porcelain", "--untracked-files=no", air_gap=air_gap)
        if status.returncode != 0 or _out(status):
            raise CodeError("checkout_failed", "the folder here has uncommitted changes, so the source's commits were not checked out")
        switch = bool(branch) and _out(_git(root, "symbolic-ref", "--short", "-q", "HEAD", air_gap=air_gap)) != branch
        known = switch and _git(root, "rev-parse", "--verify", "-q", f"refs/heads/{branch}", air_gap=air_gap).returncode == 0
        if known:
            _refuse_bare(root, f"refs/heads/{branch}", air_gap=air_gap)
        steps = ["HEAD", *([f"refs/heads/{branch}"] if known else []), head]
        if any(bundles.deletes_a_checkout(root, "HEAD", to, air_gap=air_gap) for to in steps[1:]):
            raise CodeError("checkout_failed", "a submodule folder here would be deleted; run git submodule deinit on it or move it aside, then send again")
        if any(hardened.lands_encrypted(root, old, new, air_gap=air_gap) for old, new in zip(steps, steps[1:])):
            raise CodeError("encrypted_files", "what was sent changes files this folder's own settings encrypt, and Carnivore does not run a folder's "
                                               f"own programs. in a terminal here, on branch {branch or 'you want'}: git merge --ff-only {ref or head}")
        if switch:
            _git(root, "checkout", "-q", "--no-overwrite-ignore", *(() if known else ("-B",)), branch, *(() if known else (head,)), air_gap=air_gap)
        done = _git(root, "merge", "--ff-only", "-q", "--no-overwrite-ignore", head, air_gap=air_gap)
    if done.returncode != 0:
        logger.warning("pack_migrate_checkout_failed", status=done.returncode, stderr_bytes=len(done.stderr))
        raise CodeError("checkout_failed", "git could not check the source's branch out here (this folder has its own commits that do not line up)")


def checkout_replica(root: str, sender: str, branch: str, remote: Optional[str], *, air_gap: bool) -> bool:
    if remote and not ladder.remote_has_userinfo(remote) and not air_gap and not bundles.origin_url(root) and _git(root, "rev-parse", "--verify", "HEAD", air_gap=air_gap).returncode == 0:
        _git(root, "remote", "add", "origin", ladder.https_url(remote), air_gap=air_gap)
    if _git(root, "rev-parse", "--verify", "HEAD", air_gap=air_gap).returncode == 0:
        return False
    ref = f"refs/carnivore/{sender}/heads/{branch}"
    if _git(root, "rev-parse", "--verify", "-q", ref, air_gap=air_gap).returncode != 0:
        return False
    _refuse_bare(root, ref, air_gap=air_gap)
    if _git(root, "checkout", "-q", "-B", branch, ref, air_gap=air_gap).returncode != 0:
        raise CodeError("checkout_failed", "git could not check the home's branch out in the replica folder")
    if remote and not ladder.remote_has_userinfo(remote) and not air_gap and not bundles.origin_url(root):
        _git(root, "remote", "add", "origin", ladder.https_url(remote), air_gap=air_gap)
    return True


def bring(rung: str, root: str, undo: Dict[str, Any], *, sender: str, meta: Mapping[str, Any], archive: Optional[str],
          air_gap: bool, github_login: Optional[str]) -> None:
    if rung in (ladder.RUNG_TAR, ladder.RUNG_UNITS):
        if not _is_empty(root):
            aside = f"{root}.before-move-{os.urandom(3).hex()}"
            os.rename(root, aside)
            undo["aside"] = aside
        undo["root_created"] = True
        if rung == ladder.RUNG_TAR:
            tarball.extract_tarball(str(archive), root)
        else:
            os.makedirs(root, exist_ok=True)
        return
    created = _is_empty(root)
    if rung == ladder.RUNG_GIT:
        if not created:
            raise CodeError("root_not_empty", "the target folder already holds files")
        if not hardened.NETWORK_URL.match(str(meta.get("remote") or "")):
            raise CodeError("clone_failed", "the project's remote is not a network address; send it over the link instead")
        if not github_login:
            raise CodeError("account_unresolved", "no GitHub account on the other computer can clone this project; send it over the link instead")
        gh = github_account.gh_path()
        if gh is None:
            raise CodeError("account_unresolved", "gh is not installed on the other computer; send it over the link instead")
        undo["root_created"] = True
        os.makedirs(os.path.dirname(root), exist_ok=True)
        try:
            pairs = [*gh_helper.config_pairs(github_login, gh), ("core.hooksPath", "/dev/null")]
            ladder.clone_from_origin(str(meta["remote"]), root, pairs, air_gap=air_gap)
        except RuntimeError as exc:
            raise CodeError("clone_failed", "the clone from the project's remote failed; send it over the link instead") from exc
        gh_helper.install(root, github_login, air_gap=air_gap)
        if meta.get("branch"):
            login = [part for key, value in pairs for part in ("-c", f"{key}={value}")]
            _git(root, *login, "checkout", "-q", str(meta["branch"]), air_gap=air_gap, keep_lfs=True, network=True)
        _refuse_bare(root, "HEAD", air_gap=air_gap)
        return
    if rung != ladder.RUNG_CARRIED:
        raise CodeError("bad_rung", f"unknown rung {rung!r}")
    if created:
        os.makedirs(root, exist_ok=True)
        undo["root_created"] = True
        if _git(root, "init", "-q", "-b", str(meta.get("branch") or "main"), air_gap=air_gap).returncode != 0:
            raise CodeError("checkout_failed", "git init failed on the other computer")
    elif not bundles.is_repo(root):
        raise CodeError("root_not_empty", "the target folder holds files that are not a git repository")
    bundles.apply_bundle(root, str(archive), sender, air_gap=air_gap)
    checkout_carried(root, sender, meta.get("branch"), str(meta["head"]), air_gap=air_gap)


def check(rung: str, root: str, meta: Mapping[str, Any], *, air_gap: bool) -> List[str]:
    if rung == ladder.RUNG_UNITS:
        return []
    if rung == ladder.RUNG_TAR:
        got, want = tree_stats(root), meta.get("stats") or {}
        return [] if got == {"files": want.get("files"), "bytes": want.get("bytes")} else ["tar_stats_differ"]
    head = _git(root, "rev-parse", "HEAD", air_gap=air_gap)
    return [] if head.returncode == 0 and _out(head) == meta.get("head") else ["head_differs"]


def undo_code(undo: Mapping[str, Any], root: Optional[str]) -> None:
    if root and undo.get("root_created") and os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)
    if undo.get("aside") and root and os.path.isdir(undo["aside"]) and not os.path.exists(root):
        os.rename(undo["aside"], root)


def reinstall(root: str, *, timeout: float = 900.0) -> List[str]:
    failed: List[str] = []
    for argv in tarball.install_commands(root):
        try:
            done = subprocess.run(argv, cwd=root, capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("pack_migrate_reinstall_failed", command=argv[0], error=type(exc).__name__)
            failed.append(" ".join(argv))
            continue
        if done.returncode != 0:
            failed.append(" ".join(argv))
    return failed
