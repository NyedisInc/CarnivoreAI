
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import structlog

from src.core.dev_tools import git_guard
from src.core.pack.transport import gh_helper, ladder
from src.core.swarm.gitrun import UNREADABLE_RC, FilterListUnreadable, git_env, untrusted_env

logger = structlog.get_logger()

Entry = Tuple[str, str, str]

_OWN = ("local", "worktree")
_LISTED = r"^(filter|hook|lfs|remote|url|credential|extensions)\.|^core\.(sshcommand|hookspath)$|^http\.(.*\.)?ssl(verify|cainfo|capath)$"
_POINTER = f"{shlex.quote(sys.executable)} -I -S {shlex.quote(str(Path(__file__).with_name('lfs_pointer.py')))}"
_REAL_LFS = (("clean", "git-lfs clean -- %f"), ("smudge", "git-lfs smudge -- %f"), ("process", "git-lfs filter-process"),
             ("required", "true"))
WRITES = frozenset({"checkout", "merge", "read-tree", "reset", "worktree"})
FILL_WORKTREE = ("reset", "-q", "--hard", "--no-recurse-submodules")
_NEEDS_OBJECTS = WRITES | {"bundle"}
NETWORK_URL = re.compile(r"^(?:(?:https?|ssh|git)://\S+|(?:[\w.-]+@)?[\w.-]{2,}:(?!:|//)\S+)$")
_NETWORK_START = re.compile(r"^(?:https?|ssh|git)://|^[\w.-]+@[\w.-]+:")
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
PLAIN = frozenset({"rev-parse", "symbolic-ref", "config", "for-each-ref", "rev-list", "merge-base", "cat-file", "ls-tree",
                   "diff-tree", "count-objects", "check-ref-format",
                   "check-attr", "check-ignore"})
_SUBMODULE_BLIND = ("status", "diff", "diff-files", "diff-index")
_PATCH_PRINTERS = ("diff", "log", "show")


def entries(repo: Optional[str], *, git_dir: Optional[str] = None) -> List[Entry]:
    where = ["--git-dir", git_dir] if git_dir else ["-C", str(repo)]
    try:
        done = subprocess.run(["git", *where, "config", "--null", "--show-scope", "--get-regexp", _LISTED],
                              stdin=subprocess.DEVNULL, capture_output=True, env=git_env(), timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FilterListUnreadable(f"git config did not answer ({type(exc).__name__})") from exc
    if done.returncode not in (0, 1):
        raise FilterListUnreadable(f"git config exited {done.returncode}")
    fields = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    return [(scope, *item.partition("\n")[::2]) for scope, item in zip(fields[::2], fields[1::2])]


def _name(key: str) -> str:
    return key[key.index(".") + 1:key.rindex(".")] if key.count(".") > 1 else ""


_SEALING = ("git-crypt", "crypt", "git-agecrypt", "strongbox", "openssl", "sops")


def sealing(name: str) -> bool:
    return any(name == stem or name.startswith(stem + "-") for stem in _SEALING)


def own_filters(repo: str) -> Set[str]:
    return {_name(k) for scope, k, _v in entries(repo) if scope in _OWN and k.startswith("filter.") and k.count(".") > 1}


def _names_lfs_program(found: Sequence[Entry]) -> bool:
    return any(scope in _OWN and (k.startswith(("lfs.extension.", "lfs.customtransfer.")) or k.endswith("standalonetransferagent"))
               for scope, k, _v in found)


def _partial(found: Sequence[Entry]) -> bool:
    return any(scope in _OWN and (k == "extensions.partialclone" or (k.startswith("remote.") and k.endswith((".promisor", ".partialclonefilter"))))
               for scope, k, _v in found)


def _taken_away(found: Sequence[Entry], keep_lfs: bool, raw: bool, strict: bool, seal: bool) -> List[Tuple[str, str]]:
    pairs = [("gc.auto", "0"), ("maintenance.auto", "false"), ("core.alternateRefsCommand", "true"),
             ("fetch.recurseSubmodules", "false"), ("push.recurseSubmodules", "no")]
    for scope, key, _value in found:
        if scope not in _OWN or key.count(".") < 2:
            continue
        if key.startswith("hook."):
            pairs.append((f"hook.{_name(key)}.enabled", "false"))
        elif key.startswith("filter.") and _name(key) != "lfs":
            pairs += [(f"filter.{_name(key)}.{field}", "") for field in ("clean", "smudge", "process")]
            pairs.append((f"filter.{_name(key)}.required", "true" if strict or (seal and sealing(_name(key))) else "false"))
    if not keep_lfs:
        stand_in = "" if raw else _POINTER
        return pairs + [("filter.lfs.clean", ""), ("filter.lfs.smudge", ""), ("filter.lfs.process", stand_in), ("filter.lfs.required", "false")]
    if _names_lfs_program(found):
        return pairs + [("filter.lfs.clean", ""), ("filter.lfs.smudge", ""), ("filter.lfs.process", ""), ("filter.lfs.required", "true")]
    if any(scope in _OWN and k.startswith("filter.lfs.") for scope, k, _v in found):
        pairs += [(f"filter.lfs.{field}", value) for field, value in _REAL_LFS]
    return pairs


def _remote_again(found: Sequence[Entry]) -> List[Tuple[str, str]]:
    theirs = [(k, v) for scope, k, v in found if scope not in _OWN and scope != "command"]
    login = [made for scope, k, v in found if scope in _OWN and k == gh_helper.HELPER_KEY and (made := gh_helper.rebuilt(v))]
    if any(scope in _OWN and k.startswith("http.") for scope, k, _v in found):
        login = []
    ssh = [v for k, v in theirs if k == "core.sshcommand"]
    pairs = [("core.sshCommand", ssh[-1] if ssh else "ssh")]
    pairs += [(k, v) for k, v in theirs if k.startswith("credential.") and k.endswith(".helper")]
    return pairs + ([(gh_helper.HELPER_KEY, ""), (gh_helper.HELPER_KEY, login[-1])] if login else [])


def _remote_program(found: Sequence[Entry]) -> str:
    return next((k for scope, k, _v in found if scope in _OWN and k.startswith("remote.") and k.endswith((".uploadpack", ".receivepack"))), "")


def _fetches_from_here(found: Sequence[Entry]) -> bool:
    own = [(k, v) for scope, k, v in found if scope in _OWN]
    urls: Dict[str, List[str]] = {}
    for key, value in own:
        if key.startswith("remote.") and key.endswith(".url"):
            urls.setdefault(_name(key), []).append(value)
    sources = {v if k == "extensions.partialclone" else _name(k) for k, v in own
               if k == "extensions.partialclone" or (k.startswith("remote.") and k.endswith((".promisor", ".partialclonefilter")))}
    rewritten = [v for k, v in own if k.startswith("url.") and k.endswith(".insteadof") and not NETWORK_URL.match(_name(k) + "x")]
    return any(not urls.get(name) or not all(NETWORK_URL.match(url) for url in urls[name]) for name in sources) or any(
        sources or not _NETWORK_START.match(value) for value in rewritten)


def lfs_stand_in() -> Tuple[str, ...]:
    return ("-c", f"filter.lfs.process={_POINTER}", "-c", "filter.lfs.required=false")


def add_config(env: Dict[str, str], pairs: Sequence[Tuple[str, str]]) -> Dict[str, str]:
    start = int(env.get("GIT_CONFIG_COUNT", "0"))
    for i, (key, value) in enumerate(pairs, start):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    env["GIT_CONFIG_COUNT"] = str(start + len(pairs))
    return env


def own_env(repo: Optional[str], *, command: str = "", git_dir: Optional[str] = None, air_gap: bool = False,
            keep_lfs: bool = False, network: bool = False, listing: bool = True, optional_locks: bool = True,
            raw: bool = False, strict: bool = False, seal: bool = False) -> Dict[str, str]:
    env = untrusted_env(Path(repo or "."), optional_locks=optional_locks, filters=False)
    where = git_dir or repo
    found = entries(repo, git_dir=git_dir) if listing and where and os.path.isdir(where) else None
    if found is None:
        return env
    pairs = _taken_away(found, keep_lfs, raw, strict, seal or command in WRITES)
    program = _remote_program(found)
    if command == "fetch" and not network:
        if program or _fetches_from_here(found):
            raise FilterListUnreadable(f"this folder's own git settings pick {program or 'another folder here'} to fetch from, and Carnivore "
                                       "does not run a folder's own programs. remove that setting there, then try again")
        env["GIT_ALLOW_PROTOCOL"] = "file"
    elif (network or (command in _NEEDS_OBJECTS and _partial(found))) and not air_gap:
        pairs += _remote_again(found)
        if program:
            logger.warning("pack_git_remote_kept_closed", repo=repo, setting=program)
        else:
            env["GIT_ALLOW_PROTOCOL"] = "https:ssh"
            env.pop("GIT_NO_LAZY_FETCH", None)
    return add_config(env, pairs)


def command_at(args: Sequence[str]) -> int:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-c", "-C") else 1
    return i


def guarded(args: Sequence[str]) -> List[str]:
    at = command_at(args)
    command = args[at] if at < len(args) else ""
    flags = ["--ignore-submodules=dirty"] if command in _SUBMODULE_BLIND else []
    rest = [a for a in args[at + 1:] if not (flags and a.startswith("--ignore-submodules"))]
    flags += ["--no-ext-diff", "--no-textconv"] if command in _PATCH_PRINTERS else []
    if command == "worktree" and rest[:1] == ["add"]:
        rest.insert(1, "--no-checkout")
    return [*args[:at + 1], *flags, *rest]


def command_of(args: Sequence[str]) -> str:
    return next(iter(args[command_at(args):]), "")


def add_beside_submodules(args: Sequence[str], ask: Callable[[Sequence[str]], "subprocess.CompletedProcess[bytes]"]) -> "subprocess.CompletedProcess[bytes]":
    at = command_at(args)
    cut = args.index("--", at) + 1 if "--" in args[at:] else 0
    if any(a.startswith("--pathspec-from-file") for a in args[at:]):
        return ask(args)
    listed = ask([*args[:at], "ls-files", "-s", "-z", "--full-name", "--", *(args[cut:] if cut else [":/"])])
    links = [rec.split(b"\t", 1)[1] for rec in listed.stdout.split(b"\0") if rec.startswith(b"160000")]
    if listed.returncode != 0 or not links:
        return listed if listed.returncode != 0 else ask(args)
    top = ask([*args[:at], "rev-parse", "--show-toplevel"])
    if top.returncode != 0:
        return top
    root = os.fsdecode(top.stdout.rstrip(b"\n"))
    inside = [rel for rel in map(os.fsdecode, links) if os.path.isdir(os.path.join(root, rel)) and not os.path.islink(os.path.join(root, rel))]
    done = ask([*args, *([] if cut else ["--", ":/"]), *(f":(top,exclude,literal){rel}" for rel in inside)])
    heads: List[str] = []
    for rel in inside:
        head = run(root, f"--git-dir={os.path.join(root, rel, '.git')}", "rev-parse", "-q", "--verify", "HEAD", air_gap=False)
        if head.returncode == 0:
            heads += ["--cacheinfo", f"160000,{head.stdout.decode().strip()},{rel}"]
    return ask([*args[:at], "update-index", *heads]) if heads and done.returncode == 0 else done


def lands_encrypted(repo: str, old: str, new: str, *, air_gap: bool) -> bool:
    try:
        names = {name for name in own_filters(repo) if sealing(name)}
    except FilterListUnreadable:
        return True
    if not names:
        return False
    changed = run(repo, "diff-tree", "-r", "-z", "--no-renames", "--name-only", "--diff-filter=d", old or _EMPTY_TREE, new, "--", air_gap=air_gap)
    with tempfile.TemporaryDirectory(prefix="carry-attr-") as scratch:
        index = {"GIT_INDEX_FILE": os.path.join(scratch, "index")}
        laid = run(repo, "read-tree", new, air_gap=air_gap, extra=index)
        read = run(repo, "check-attr", "--cached", "-z", "--stdin", "filter", air_gap=air_gap, extra=index, stdin=changed.stdout)
    return any(done.returncode != 0 for done in (changed, laid, read)) or any(
        os.fsdecode(value) in names for value in read.stdout.split(b"\0")[2::3])


def plain(args: Sequence[str]) -> bool:
    at = command_at(args)
    return at < len(args) and (args[at] in PLAIN or list(args[at:at + 2]) == ["worktree", "list"])


def run(repo: str, *args: str, air_gap: bool, timeout: float = 300.0, extra: Optional[Mapping[str, str]] = None,
        stdin: Optional[bytes] = None, keep_lfs: bool = False, network: bool = False,
        optional_locks: bool = True, raw: bool = False, strict: bool = False) -> "subprocess.CompletedProcess[bytes]":
    def ask(words: Sequence[str]) -> "subprocess.CompletedProcess[bytes]":
        return _run(repo, words, air_gap=air_gap, timeout=timeout, extra=extra, stdin=stdin, keep_lfs=keep_lfs, network=network,
                    optional_locks=optional_locks, raw=raw, strict=strict)

    return add_beside_submodules(args, ask) if command_of(args) == "add" else ask(args)


def _run(repo: str, args: Sequence[str], *, air_gap: bool, timeout: float, extra: Optional[Mapping[str, str]], stdin: Optional[bytes],
         keep_lfs: bool, network: bool, optional_locks: bool, raw: bool, strict: bool) -> "subprocess.CompletedProcess[bytes]":
    argv = ["git", "-C", repo, "-c", "safe.bareRepository=explicit", *guarded(args)]
    if not git_guard.git_available():
        return subprocess.CompletedProcess(argv, 127, b"", b"git is not installed")
    try:
        env = own_env(repo, command=command_of(args), air_gap=air_gap, keep_lfs=keep_lfs, network=network, listing=network or not plain(args),
                      optional_locks=optional_locks, raw=raw, strict=strict)
    except FilterListUnreadable as exc:
        logger.warning("pack_git_not_run_unguarded", repo=repo, error=str(exc))
        return subprocess.CompletedProcess(argv, UNREADABLE_RC, b"", str(exc).encode())
    return ladder.run(argv, air_gap=air_gap, env={**env, **(extra or {})}, stdin=stdin, timeout=timeout, inherit_env=False)


def checked_out_submodules(repo: str, *, air_gap: bool) -> List[str]:
    listed = run(repo, "ls-files", "-s", "-z", air_gap=air_gap)
    links = [os.fsdecode(rec.split(b"\t", 1)[1]) for rec in listed.stdout.split(b"\0") if rec.startswith(b"160000")]
    return [rel for rel in links if not os.path.islink(os.path.join(repo, rel)) and os.path.lexists(os.path.join(repo, rel, ".git"))]


def dirty_submodules(repo: str, *, air_gap: bool) -> List[str]:
    found: List[str] = []
    for rel in checked_out_submodules(repo, air_gap=air_gap):
        inner = os.path.join(repo, rel)
        done = run(inner, "status", "--porcelain", "--untracked-files=normal", air_gap=air_gap)
        if done.returncode != 0 or done.stdout.strip() or dirty_submodules(inner, air_gap=air_gap):
            found.append(rel)
    return found
