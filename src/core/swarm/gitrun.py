
from __future__ import annotations

import functools
import os
import re
import signal
import subprocess
from src.core.dev_tools import git_guard
import tempfile
from pathlib import Path
from typing import Dict, Optional

import structlog

logger = structlog.get_logger()

GRACE_S = 5
NO_GIT_RC = 127
MAX_OUT = 8_000_000
EXTRA_ENV_KEYS = frozenset({"GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"})
LOW_PRIORITY_NICE = 10
_KEEP_PREFIXES = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_SSH", "GIT_ASKPASS")


def git_env(*, optional_locks: bool = True) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith(_KEEP_PREFIXES)}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    if not optional_locks:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _killpg(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _reap(proc: "subprocess.Popen[bytes]") -> None:
    try:
        proc.wait(timeout=GRACE_S)
    except subprocess.TimeoutExpired:
        pass


_UNTRUSTED_CONFIG = (
    ("core.fsmonitor", "false"), ("core.hooksPath", "/dev/null"), ("core.sshCommand", "false"), ("core.askPass", ""),
    ("core.pager", "cat"), ("core.editor", "false"), ("sequence.editor", "false"), ("credential.helper", ""),
    ("log.showSignature", "false"), ("gpg.program", "false"), ("gpg.openpgp.program", "false"),
    ("gpg.x509.program", "false"), ("gpg.ssh.program", "false"), ("diff.submodule", "short"),
    ("status.submoduleSummary", "false"), ("submodule.recurse", "false"),
    ("diff.autoRefreshIndex", "false"), ("hook.post-index-change.enabled", "false"),
)
_UNTRUSTED_ENV = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_PAGER": "cat", "GIT_EDITOR": "false",
                  "GIT_SEQUENCE_EDITOR": "false"}
UNREADABLE_RC = 126
_MIN_GIT = (2, 31)
_SUBMODULE_BLIND = ("status", "diff", "diff-files", "diff-index")
_PATCH_PRINTERS = ("diff", "log", "show")
_NO_FILTER_COMMANDS = ("rev-parse", "config", "symbolic-ref", "merge-base", "rev-list", "for-each-ref", "cat-file",
                       "ls-tree", "diff-tree", "log", "show", "init", "remote", "check-ignore", "write-tree",
                       "commit-tree", "update-ref")


class FilterListUnreadable(OSError):
    pass


@functools.lru_cache(maxsize=1)
def _git_version() -> "tuple[int, int]":
    try:
        done = subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, capture_output=True, env=git_env(),
                              timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FilterListUnreadable(f"git --version did not answer ({type(exc).__name__})") from exc
    found = re.search(rb"(\d+)\.(\d+)", done.stdout)
    if not found:
        raise FilterListUnreadable("git did not say its version")
    return int(found[1]), int(found[2])


def _filter_names(repo: Path) -> "list[str]":
    try:
        done = subprocess.run(["git", "-C", str(repo), "config", "--null", "--name-only", "--get-regexp", r"^filter\."],
                              stdin=subprocess.DEVNULL, capture_output=True,
                              env=untrusted_env(repo, filters=False), timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FilterListUnreadable(f"git config did not answer ({type(exc).__name__})") from exc
    if done.returncode not in (0, 1):
        raise FilterListUnreadable(f"git config exited {done.returncode}")
    keys = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    return sorted({k[len("filter."):k.rindex(".")] for k in keys if k.startswith("filter.") and k.count(".") > 1})


def untrusted_env(repo: Path, *, optional_locks: bool = True, filters: bool = True,
                  optional_filters: bool = False) -> Dict[str, str]:
    if _git_version() < _MIN_GIT:
        raise FilterListUnreadable("this git is older than 2.31 and ignores the settings that keep a folder's "
                                   "programs from running: update git to read this folder")
    pairs = list(_UNTRUSTED_CONFIG)
    for name in (_filter_names(repo) if filters else []):
        pairs += [(f"filter.{name}.{field}", "") for field in ("clean", "smudge", "process")]
        if optional_filters:
            pairs.append((f"filter.{name}.required", "false"))
    env = {**git_env(optional_locks=optional_locks), **_UNTRUSTED_ENV, "GIT_CONFIG_COUNT": str(len(pairs))}
    for i, (key, value) in enumerate(pairs):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    return env


def _command_at(args: "tuple[str, ...]") -> int:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] == "-c" else 1
    return i


def _read_only_flags(command: str) -> "list[str]":
    flags = ["--ignore-submodules=dirty"] if command in _SUBMODULE_BLIND else []
    return flags + (["--no-ext-diff", "--no-textconv"] if command in _PATCH_PRINTERS else [])


def run_git(repo: Path, *args: str, timeout: float, optional_locks: bool = True, untrusted_repo: bool = False,
            max_out: Optional[int] = None, extra_env: Optional[Dict[str, str]] = None,
            low_priority: bool = False, input_bytes: Optional[bytes] = None, exact_paths: bool = False,
            optional_filters: bool = False) -> "subprocess.CompletedProcess[str]":
    if not git_guard.git_available():
        return subprocess.CompletedProcess(["git", *args], NO_GIT_RC, "", "")
    limit = MAX_OUT if max_out is None else max_out
    if untrusted_repo:
        at = _command_at(args)
        command = args[at] if at < len(args) else ""
        try:
            env = untrusted_env(repo, optional_locks=optional_locks, filters=command not in _NO_FILTER_COMMANDS,
                                optional_filters=optional_filters)
        except FilterListUnreadable as exc:
            logger.warning("git_not_run_unguarded", repo=str(repo), error=str(exc))
            return subprocess.CompletedProcess(["git", *args], UNREADABLE_RC, "", "")
        args = (*args[:at + 1], *_read_only_flags(command), *args[at + 1:])
    else:
        env = git_env(optional_locks=optional_locks)
    if extra_env:
        unknown = set(extra_env) - EXTRA_ENV_KEYS
        if unknown:
            raise ValueError(f"run_git extra_env keys not allowed: {sorted(unknown)}")
        env.update(extra_env)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as feed:
        if input_bytes is not None:
            feed.write(input_bytes)
            feed.seek(0)
        proc = subprocess.Popen(["git", "-C", str(repo), "--literal-pathspecs", *args],
                                stdin=feed if input_bytes is not None else subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.DEVNULL, env=env,
                                start_new_session=True)
        if low_priority:
            try:
                os.setpriority(os.PRIO_PROCESS, proc.pid, LOW_PRIORITY_NICE)
            except OSError:
                pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _killpg(proc.pid, signal.SIGTERM)
            _reap(proc)
            if proc.poll() is None:
                _killpg(proc.pid, signal.SIGKILL)
                _reap(proc)
            raise
        except BaseException:
            _killpg(proc.pid, signal.SIGKILL)
            _reap(proc)
            raise
        out.seek(0)
        data = out.read(limit + 1)
        if len(data) > limit and max_out is None:
            return subprocess.CompletedProcess(proc.args, -1, "", "")
        return subprocess.CompletedProcess(proc.args, proc.returncode,
                                           data[:limit].decode("utf-8", "replace" if untrusted_repo and not exact_paths else "surrogateescape"), "")
