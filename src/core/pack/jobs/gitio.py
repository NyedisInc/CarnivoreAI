
from __future__ import annotations

import subprocess
from typing import Mapping, Optional, Sequence

import structlog

from src.core.dev_tools import git_guard
from src.core.pack.jobs.types import JobError
from src.core.pack.transport import hardened

log = structlog.get_logger()

_FIXED_CONFIG = (
    "core.autocrlf=false", "core.safecrlf=false", "core.fsmonitor=false", "core.untrackedCache=false", "core.splitIndex=false", "core.hooksPath=/dev/null",
    "gc.auto=0", "maintenance.auto=false", "filter.lfs.process=", "filter.lfs.required=false", "filter.lfs.clean=cat",
    "filter.lfs.smudge=cat",
)
_IDENTITY = {"GIT_AUTHOR_NAME": "carnivore-jobs", "GIT_AUTHOR_EMAIL": "jobs@carnivore.invalid",
             "GIT_COMMITTER_NAME": "carnivore-jobs", "GIT_COMMITTER_EMAIL": "jobs@carnivore.invalid"}
_NO_COPY = ". if this folder encrypts files with its own git settings, a job cannot run in a copy of it"
_HINTS = {"add": ". if this folder encrypts files with its own git settings, commit those changes there first",
          "reset": _NO_COPY, "checkout": _NO_COPY}


def _environment(extra: Optional[Mapping[str, str]], repo: Optional[str], git_dir: Optional[str], args: Sequence[str]) -> dict:
    verb = hardened.command_of(args)
    env = hardened.own_env(repo, command=verb, git_dir=git_dir, listing=not hardened.plain(args), optional_locks=False, seal=verb == "add")
    env.update(_IDENTITY)
    if extra:
        env.update(extra)
    return env


def run(args: Sequence[str], *, git_dir: Optional[str] = None, work_tree: Optional[str] = None, cwd: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None, input: Optional[bytes] = None, check: bool = True,
        timeout: float = 300.0, quiet_fail: bool = False) -> "subprocess.CompletedProcess[bytes]":
    def ask(words: Sequence[str]) -> "subprocess.CompletedProcess[bytes]":
        return _run(words, git_dir=git_dir, work_tree=work_tree, cwd=cwd, env=env, input=input, check=check, timeout=timeout, quiet_fail=quiet_fail)

    return hardened.add_beside_submodules(args, ask) if hardened.command_of(args) == "add" else ask(args)


def _run(args: Sequence[str], *, git_dir: Optional[str], work_tree: Optional[str], cwd: Optional[str], env: Optional[Mapping[str, str]],
         input: Optional[bytes], check: bool, timeout: float, quiet_fail: bool) -> "subprocess.CompletedProcess[bytes]":
    if not git_guard.git_available():
        raise JobError("git_missing", "git is not installed on this computer", 503)
    argv = ["git"]
    for item in _FIXED_CONFIG:
        argv += ["-c", item]
    if git_dir is not None:
        argv.append(f"--git-dir={git_dir}")
    if work_tree is not None:
        argv.append(f"--work-tree={work_tree}")
    args = hardened.guarded(args)
    argv += args
    verb = hardened.command_of(args) or "git"
    repo = args[args.index("-C") + 1] if "-C" in args[:hardened.command_at(args)] else cwd
    try:
        child = _environment(env, repo, git_dir, args)
    except hardened.FilterListUnreadable as exc:
        raise JobError("git_failed", f"git {verb} was not run: {exc}") from exc
    try:
        cp = subprocess.run(argv, cwd=cwd, env=child, input=input, capture_output=True, timeout=timeout, shell=False)
    except subprocess.TimeoutExpired as exc:
        raise JobError("git_timeout", f"git {verb} took longer than {int(timeout)} seconds") from exc
    except FileNotFoundError as exc:
        raise JobError("git_missing", "git is not installed on this computer", 503) from exc
    if cp.returncode != 0:
        if check or not quiet_fail:
            log.warning("jobs_git_failed", verb=verb, returncode=cp.returncode, stderr_bytes=len(cp.stderr))
        if check:
            raise JobError("git_failed", f"git {verb} exited {cp.returncode}{_HINTS.get(verb, '')}")
    return cp


def out(cp: "subprocess.CompletedProcess[bytes]") -> str:
    return cp.stdout.decode("utf-8", "replace").rstrip("\n")
