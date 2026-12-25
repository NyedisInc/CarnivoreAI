#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/core/web_bundle"))
import inputs  # noqa: E402

LOCK_WAIT_S = 2100
LOCK_HELD = "CLOUDE_DIST_BUILD_LOCKED"
INSTALLED = ".installed-lock-hash"
BUNDLE_TEST = "tests/test_no_remote_assets.py"


class CannotTry(Exception):
    pass


class BuildFailed(Exception):
    pass


def say(msg: str) -> None:
    print(f"web-bundle: {msg}", file=sys.stderr, flush=True)


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise CannotTry(f"git {args[0]} failed: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def no_git_cleanup() -> dict[str, str]:
    count = os.environ.get("GIT_CONFIG_COUNT", "")
    n = int(count) if count.isdigit() else 0
    return {"GIT_CONFIG_COUNT": str(n + 2), f"GIT_CONFIG_KEY_{n}": "gc.auto", f"GIT_CONFIG_VALUE_{n}": "0",
            f"GIT_CONFIG_KEY_{n + 1}": "maintenance.auto", f"GIT_CONFIG_VALUE_{n + 1}": "false"}


def common_dir(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()


def kept_folder(repo: Path) -> Path:
    if os.environ.get("CLOUDE_DIST_BUILD_DIR"):
        return Path(os.environ["CLOUDE_DIST_BUILD_DIR"])
    root = os.environ.get("CLOUDE_WORKTREE_ROOT") or Path.home() / "dev-worktrees" / common_dir(repo).parent.name
    return Path(root) / ".dist-build"


def take_lock(kept: Path) -> int:
    kept.mkdir(parents=True, exist_ok=True)
    fd = os.open(kept / "lock", os.O_RDWR | os.O_CREAT, 0o644)
    deadline, told = time.monotonic() + LOCK_WAIT_S, False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.set_inheritable(fd, True)
            return fd
        except BlockingIOError:
            if time.monotonic() > deadline:
                raise CannotTry(f"another build held {kept} for {LOCK_WAIT_S // 60} minutes") from None
            if not told:
                say(f"waiting for another build that holds {kept}")
                told = True
            time.sleep(1)


def prepare_tree(repo: Path, kept: Path, sha: str) -> Path:
    tree = kept / "tree"
    known = subprocess.run(["git", "-C", str(tree), "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"],
                           capture_output=True, text=True).stdout.split("\n") if tree.is_dir() else []
    ours = len(known) >= 2 and Path(known[0]).resolve() == tree.resolve() and Path(known[1]).resolve() == common_dir(repo)
    if not ours:
        shutil.rmtree(tree, ignore_errors=True)
        git(repo, "worktree", "prune")
        git(repo, "worktree", "add", "--quiet", "--detach", "--force", str(tree), sha)
    for name in ("index.lock", "HEAD.lock"):
        Path(tree, git(tree, "rev-parse", "--git-path", name)).unlink(missing_ok=True)
    git(tree, "checkout", "--quiet", "--force", "--detach", sha)
    git(tree, "clean", "-xffdq", "-e", "/web/node_modules")
    return tree


def install(tree: Path) -> None:
    web, key = tree / "web", hashlib.sha256()
    for name in ("package.json", "package-lock.json"):
        key.update((web / name).read_bytes() + b"\0")
    modules, want = web / "node_modules", key.hexdigest()
    if modules.is_symlink():
        raise CannotTry(f"{modules} is a symlink; npm ci would empty its target (#924). Remove it and run this again")
    for tool in ("node", "npm"):
        if shutil.which(tool) is None:
            raise CannotTry(f"{tool} is not on PATH, so the front end cannot be built here")
    mark = modules / INSTALLED
    if mark.is_file() and mark.read_text() == want:
        return
    say("installing packages (the lock file changed, or this is the first build here)")
    done = subprocess.run(["npm", "ci", "--no-fund", "--no-audit"], cwd=web, stdout=sys.stderr)
    if done.returncode != 0:
        raise CannotTry(f"npm ci failed in {web}")
    mark.write_text(want)


def judge(repo: Path, tree: Path) -> None:
    for python in (os.environ.get("CARNIVORE_GATE_PYTHON"), common_dir(repo).parent / "venv/bin/python3"):
        if python and subprocess.run([python, "-c", "import pytest"], capture_output=True).returncode == 0:
            break
    else:
        raise CannotTry(f"no python3 with pytest to run {BUNDLE_TEST} (looked at CARNIVORE_GATE_PYTHON and the main checkout's venv)")
    done = subprocess.run([python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short", BUNDLE_TEST], cwd=tree, stdout=sys.stderr,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if done.returncode == 1:
        raise BuildFailed(f"{BUNDLE_TEST} refused the built front end; the last good one is kept and is now old")
    if done.returncode != 0:
        raise CannotTry(f"{BUNDLE_TEST} could not run on the built front end (pytest exit {done.returncode})")


def replace_folder(new: Path, target: Path) -> None:
    fresh, old = target.with_name(f"{target.name}.new"), target.with_name(f"{target.name}.old")
    for leftover in (fresh, old):
        shutil.rmtree(leftover, ignore_errors=True)
    shutil.copytree(new, fresh)
    if target.exists():
        target.rename(old)
    fresh.rename(target)
    shutil.rmtree(old, ignore_errors=True)


def build(repo: Path, kept: Path, sha: str) -> Path:
    tree, dist = prepare_tree(repo, kept, sha), kept / "dist"
    want = inputs.digest(tree)
    if inputs.recorded(dist) == want:
        say(f"nothing that feeds the front end changed: reusing the built files for {sha[:12]}")
        return dist
    if inputs.recorded(tree / inputs.DIST) == want:
        say(f"{sha[:12]} carries its own fresh built files")
    else:
        install(tree)
        say(f"building the front end of {sha[:12]}")
        done = subprocess.run(["npm", "run", "build"], cwd=tree / "web", stdout=sys.stderr)
        if done.returncode != 0 or inputs.recorded(tree / inputs.DIST) != want:
            raise BuildFailed(f"the front end of {sha} did not build (npm exit {done.returncode}); the last good one is kept and is now old")
    judge(repo, tree)
    replace_folder(tree / inputs.DIST, dist)
    return dist


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="web_bundle.py")
    ap.add_argument("verb", choices=("build", "tree", "lock"))
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--sha", default="HEAD")
    ap.add_argument("--out", type=Path, help="with build: also make this folder an exact copy of the bundle")
    split = argv.index("--") if "--" in argv else len(argv)
    a, command = ap.parse_args(argv[:split]), argv[split + 1:]
    if (a.verb == "lock") != bool(command):
        ap.error("lock needs a command after --, and only lock takes one")
    try:
        kept = kept_folder(a.repo)
        if os.environ.get(LOCK_HELD) != str(kept):
            take_lock(kept)
        if a.verb == "lock":
            os.execvpe(command[0], command, {**os.environ, **no_git_cleanup(), LOCK_HELD: str(kept)})
        sha = git(a.repo, "rev-parse", "--verify", f"{a.sha}^{{commit}}")
        if a.verb == "tree":
            answer = prepare_tree(a.repo, kept, sha)
            install(answer)
        else:
            answer = build(a.repo, kept, sha)
            if a.out:
                replace_folder(answer, a.out)
        print(answer)
        return 0
    except BuildFailed as exc:
        print(f"web-bundle: FAILED - {exc}", file=sys.stderr)
        return 1
    except (CannotTry, OSError) as exc:
        print(f"web-bundle: COULD NOT BUILD - {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
