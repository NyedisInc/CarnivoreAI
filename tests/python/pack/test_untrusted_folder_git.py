
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core import project_worktree, secret_scan
from src.core.pack.carry import land, scan, send, wip
from src.core.pack.carry import worktree as carry_worktree
from src.core.pack.jobs import folders, gitio, snapshot
from src.core.pack.jobs import land as job_land
from src.core.pack.jobs.store import JobStore
from src.core.pack.jobs.types import JobError
from src.core.pack.migrate import code
from src.core.pack.migrate.receive import MigrateRefused
from src.core.pack.send import follow
from src.core.pack.transport import bundles, gh_helper, github_account, hardened, publish_git, repo_guard
from src.core.project_pack import git_check
from src.core.session_git import reader
from src.core.worktrees import cleanup, launch
from src.core.worktrees.store import WorktreeRecord, WorktreeStore
from src.plugins.crate import constants as crate_constants
from src.plugins.crate import project_git

_FAKE_LFS = '''
import hashlib, os, subprocess, sys
mode, log = sys.argv[1], sys.argv[2]
open(log, "a").write(mode + "\\n")
data = sys.stdin.buffer.read()
spec = b"version https://git-lfs.github.com/spec/v1\\n"
store = os.path.join(subprocess.check_output(["git", "rev-parse", "--absolute-git-dir"]).decode().strip(), "fakelfs")
if mode == "clean" and not data.startswith(spec):
    oid = hashlib.sha256(data).hexdigest()
    os.makedirs(store, exist_ok=True)
    open(os.path.join(store, oid), "wb").write(data)
    data = spec + b"oid sha256:%s\\nsize %d\\n" % (oid.encode(), len(data))
elif mode == "smudge" and data.startswith(spec):
    held = os.path.join(store, data.split(b"sha256:")[1].split()[0].decode())
    if os.path.exists(held):
        data = open(held, "rb").read()
sys.stdout.buffer.write(data)
'''


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.rstrip("\n")


def _repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    for name, body in files.items():
        (path / name).write_bytes(body)
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "first")
    return path


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fake, lfs_log, ran = tmp_path / "fake_lfs.py", tmp_path / "lfs.log", tmp_path / "ran.log"
    fake.write_text(_FAKE_LFS)
    command = f"'{sys.executable}' {fake}"
    config = tmp_path / "gitconfig"
    config.write_text(f'[user]\n\tname = t\n\temail = t@t\n[protocol "file"]\n\tallow = always\n'
                      f'[filter "lfs"]\n\tclean = {command} clean {lfs_log}\n\tsmudge = {command} smudge {lfs_log}\n\trequired = true\n'
                      f'[filter "upper"]\n\tclean = tr a-z A-Z\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_NO_LAZY_FETCH", "0")
    return SimpleNamespace(root=tmp_path, ran=ran, lfs_log=lfs_log)


def _hostile(world: SimpleNamespace, name: str = "h") -> Path:
    repo = _repo(world.root / name, {"a.txt": b"one\n", ".gitattributes": b"*.txt filter=evil\n"})
    program = f"sh -c 'echo ran >> {world.ran}; cat'"
    for key in ("core.fsmonitor", "filter.evil.clean", "filter.evil.smudge", "core.sshCommand"):
        _git(repo, "config", key, program)
    _git(repo, "config", "filter.evil.required", "true")
    for hook in ("post-index-change", "reference-transaction", "post-checkout"):
        path = repo / ".git" / "hooks" / hook
        path.write_text(f"#!/bin/sh\necho {hook} >> '{world.ran}'\n")
        path.chmod(0o755)
    (repo / "a.txt").write_bytes(b"two\n")
    return repo


def test_scanning_and_checking_a_folder_starts_nothing(world) -> None:
    repo = _hostile(world)
    assert scan.scan_project(str(repo)).repos[0].dirty == 1
    assert "modified or staged tracked files" in git_check.inspect_repo(str(repo), ".").problems
    assert not world.ran.exists()
    _git(repo, "config", "filter..clean", f"sh -c 'echo nameless >> {world.ran}; cat'")
    (repo / ".gitattributes").write_text("*.txt filter=\n")
    (repo / "a.txt").write_bytes(b"six\n")
    assert scan.scan_project(str(repo)).repos[0].dirty == 2
    assert git_check.inspect_repo(str(repo), ".").problems
    assert not world.ran.exists()


def test_capturing_and_bundling_work_starts_nothing_and_keeps_the_bytes(world) -> None:
    repo = _hostile(world)
    ref = wip.ref_name("op", ".")
    made = wip.capture(str(repo), ref)
    send._bundle(str(repo), str(world.root / "w.bundle"), ref, _git(repo, "rev-parse", "HEAD"), False, False)
    assert _git(repo, "show", f"{made['wip']}:a.txt") == "two"
    assert not world.ran.exists()


def test_job_worktree_and_export_git_calls_start_nothing(world) -> None:
    repo = _hostile(world)
    gitio.run(["-C", str(repo), "status", "--porcelain"])
    gitio.run(["add", "-A"], git_dir=str(repo / ".git"), work_tree=str(repo), cwd=str(repo), env={"GIT_INDEX_FILE": str(world.root / "idx")})
    record = WorktreeRecord(path=str(repo), repo=str(repo), branch="main", base_branch="main", created_at=0.0, removed_at=None)
    assert len(asyncio.run(cleanup.inspect(record)).dirty) == 1
    code, _out, err = asyncio.run(project_worktree.run_git(["-C", str(repo), "worktree", "add", str(world.root / "wt"), "-b", "x"]))
    assert code == 0, err
    assert project_git.snapshot(str(repo)).block is not None
    assert not world.ran.exists()


def test_publishing_fails_rather_than_run_or_skip_a_folder_filter(world) -> None:
    repo = world.root / "new"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "filter.evil.clean", f"sh -c 'echo ran >> {world.ran}; cat'")
    _git(repo, "config", "filter.evil.required", "true")
    (repo / ".gitattributes").write_text("*.txt filter=evil\n")
    (repo / "a.txt").write_text("secret\n")
    index = publish_git.PrivateIndex(str(repo))
    with pytest.raises(publish_git.GitStepFailed):
        index.stage()
    index.discard()
    assert not world.ran.exists()


def test_an_encrypting_filter_never_sends_a_changed_file_as_plain_text(world) -> None:
    repo = _repo(world.root / "crypt", {"k.txt": b"sealed\n", ".gitattributes": b"*.txt filter=git-crypt\n"})
    _git(repo, "config", "filter.git-crypt.clean", "false")
    _git(repo, "config", "filter.git-crypt.required", "true")
    assert wip.capture(str(repo), wip.ref_name("op", "c")) is None
    (repo / "k.txt").write_bytes(b"plaintext!\n")
    with pytest.raises(wip.WipError, match="commit them"):
        wip.capture(str(repo), wip.ref_name("op", "c"))


def test_lfs_files_go_there_and_change_again_without_git_lfs_running(world) -> None:
    one, two = b"\0one" * 500, b"\0two" * 500
    source = _repo(world.root / "src" / "sub", {".gitattributes": b"*.bin filter=lfs\n", "big.bin": one, "same.bin": two})
    assert _git(source, "cat-file", "blob", "HEAD:big.bin").startswith("version https://git-lfs")
    target = world.root / "dst"
    target.mkdir()
    head = _git(source, "rev-parse", "HEAD")
    world.lfs_log.write_text("")

    def carry(op: str) -> None:
        ref, bundle = wip.ref_name(op, "sub"), world.root / f"{op}.bundle"
        made = wip.capture(str(source), ref)
        send._bundle(str(source), str(bundle), ref, head, True, False)
        unit = {"kind": "repo", "rel": "sub", "branch": "main", "head": head, "commits": True, "remote": None, "src": str(source), **made}
        assert land.apply_repo(str(target), "iid-a", unit, str(bundle), ref, air_gap=False)["restored"]
        wip.drop(str(source), ref)

    carry("op1")
    assert (target / "sub" / "big.bin").read_bytes() == one and (target / "sub" / "same.bin").read_bytes() == two
    (source / "big.bin").write_bytes(b"\0new" * 500)
    carry("op2")
    assert (target / "sub" / "big.bin").read_bytes() == b"\0new" * 500 and (target / "sub" / "same.bin").read_bytes() == two
    assert world.lfs_log.read_text() == ""


def test_the_badge_reads_a_repository_that_requires_git_lfs(world) -> None:
    repo = _repo(world.root / "badge", {".gitattributes": b"*.bin filter=lfs\n", "big.bin": b"\0one" * 500})
    world.lfs_log.write_text("")
    (repo / "big.bin").write_bytes(b"\0one" * 500)
    clean = reader.read_session_git(repo)
    (repo / "big.bin").write_bytes(b"\0two" * 500)
    edited = reader.read_session_git(repo)
    assert clean.state != "unknown" and clean.counts.unstaged == 0
    assert edited.counts.unstaged == 1
    assert world.lfs_log.read_text() == ""


def test_the_owners_global_filter_and_a_partial_clone_keep_working(world) -> None:
    home = _repo(world.root / "home", {".gitattributes": b"*.up filter=upper\n", "a.up": b"ab\n", "big": b"x" * 100})
    (home / "a.up").write_bytes(b"cd\n")
    made = wip.capture(str(home), wip.ref_name("op", "g"))
    assert _git(home, "show", f"{made['wip']}:a.up") == "CD"
    (home / "big").write_bytes(b"y" * 100)
    _git(home, "commit", "-q", "-am", "second")
    for allowed in ("allowFilter", "allowAnySHA1InWant"):
        _git(home, "config", f"uploadpack.{allowed}", "true")
    ssh, part = world.root / "ssh.sh", world.root / "part"
    ssh.write_text('shift\nexec sh -c "$*"\n')
    with (world.root / "gitconfig").open("a") as config:
        config.write(f'[core]\n\tsshCommand = sh {ssh}\n[ssh]\n\tvariant = simple\n')
    subprocess.run(["git", "clone", "-q", "--filter=blob:none", f"ssh://far{home}", str(part)], check=True, capture_output=True)
    done = hardened.run(str(part), "bundle", "create", str(world.root / "p.bundle"), "--branches", air_gap=False)
    assert done.returncode == 0, done.stderr
    bundles.apply_bundle(str(part), str(world.root / "p.bundle"), "iid-a", air_gap=False)


def test_work_inside_a_submodule_is_seen_without_running_its_programs(world) -> None:
    inner = _repo(world.root / "lib", {"f": b"1\n"})
    outer = _repo(world.root / "outer", {"g": b"1\n"})
    _git(outer, "submodule", "add", "-q", str(inner), "lib")
    _git(outer, "commit", "-q", "-m", "sub")
    _git(outer / "lib", "config", "core.fsmonitor", f"sh -c 'echo ran >> {world.ran}'")
    assert hardened.dirty_submodules(str(outer), air_gap=False) == []
    (outer / "lib" / "f").write_bytes(b"2\n")
    assert hardened.dirty_submodules(str(outer), air_gap=False) == ["lib"]
    assert scan.scan_project(str(outer)).repos[0].dirty == 0
    assert not world.ran.exists()


def _fetching(world: SimpleNamespace, how: str) -> Path:
    source, repo = _repo(world.root / "second", {"a.txt": b"1\n"}), _repo(world.root / "asks", {"a.txt": b"1\n"})
    partial = '[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialClone = origin\n[remote "origin"]\n\tpromisor = true\n'
    program = f"sh -c 'echo ran >> {world.ran}; exit 1' x"
    with (source / ".git" / "config").open("a") as config:
        config.write(f'{partial}\turl = ssh://nowhere.invalid/x\n[core]\n\tsshCommand = "{program}"\n'
                     "[uploadpack]\n\tallowFilter = true\n\tallowAnySHA1InWant = true\n")
    with (repo / ".git" / "config").open("a") as config:
        config.write(f"{partial}\turl = {source}\n" + (f'\tuploadpack = "{program}"\n' if how == "program" else ""))
    (repo / ".git" / "HEAD").write_text("1" * 40 + "\n")
    return repo


@pytest.mark.parametrize("how", ["program", "folder"])
def test_a_missing_object_is_never_fetched_from_where_the_folder_says(world, how: str) -> None:
    repo = _fetching(world, how)
    path = str(repo)
    subprocess.run(["git", "-C", path, "cat-file", "-t", "HEAD"], capture_output=True, check=False)
    assert world.ran.exists(), "the attack does not work on plain git, so this test proves nothing"
    world.ran.unlink()
    full = str(world.root / "full.bundle")
    _git(world.root / "second", "bundle", "create", full, "--all")
    record = WorktreeRecord(path=path, repo=path, branch="main", base_branch="main", created_at=0.0, removed_at=None)
    looks = {
        "scan": lambda: scan.scan_project(path), "pack check": lambda: git_check.inspect_repo(path, "."),
        "describe": lambda: code.describe(path, air_gap=False), "describe, air gap": lambda: code.describe(path, air_gap=True),
        "tree": lambda: repo_guard.tree_refusal(path, "HEAD", air_gap=False), "capture": lambda: wip.capture(path, wip.ref_name("op", ".")),
        "job": lambda: gitio.run(["-C", path, "cat-file", "-t", "HEAD"], check=False), "cleanup": lambda: asyncio.run(cleanup.inspect(record)),
        "export": lambda: project_git.snapshot(path), "secrets": lambda: secret_scan._git_tracked_files(repo),
        "branch": lambda: bundles.carry_branch(path), "bundle": lambda: hardened.run(path, "bundle", "create", str(world.root / "b"), "HEAD", air_gap=False),
        "checkout": lambda: hardened.run(path, "checkout", "-q", "HEAD", air_gap=False, network=True),
        "receive": lambda: bundles.apply_bundle(path, full, "iid-a", air_gap=False),
        "park": lambda: gitio.run(["fetch", "--no-tags", full, "+refs/heads/main:refs/x"], cwd=path),
    }
    for name, look in looks.items():
        try:
            look()
        except (wip.WipError, bundles.BundleError, JobError) as exc:
            assert name not in ("receive", "park") or "remove that setting" in str(exc)
        assert not world.ran.exists(), name


def test_storing_work_never_runs_a_submodules_own_filter(world) -> None:
    inner = _repo(world.root / "lib", {"f.txt": b"1\n", ".gitattributes": b"*.txt filter=evil\n"})
    outer = _repo(world.root / "outer", {"g": b"1\n"})
    for name in ("lib", "moved", "gone"):
        _git(outer, "submodule", "add", "-q", str(inner), name)
    _git(outer, "commit", "-q", "-m", "sub")
    (outer / "moved" / "f.txt").write_bytes(b"2\n")
    _git(outer / "moved", "commit", "-q", "-am", "moved on")
    for name in ("lib", "moved"):
        _git(outer / name, "config", "filter.evil.clean", f"sh -c 'echo ran >> {world.ran}; cat'")
        (outer / name / "f.txt").write_bytes(b"3\n")
    (outer / "g").write_bytes(b"2\n")
    shutil.rmtree(outer / "gone")
    names = ("lib", "moved", "gone")
    want = "\n".join(f"160000 commit {_git(outer / name, 'rev-parse', 'HEAD')}\t{name}" for name in names[:2])

    made = wip.capture(str(outer), wip.ref_name("op", "."))
    assert not world.ran.exists()
    assert _git(outer, "ls-tree", made["wip"], *names) == want
    snap = snapshot.take(str(outer), "uid12345", "job_0123456789ab", jobs_root=world.root / "jobs")
    index = publish_git.PrivateIndex(str(outer))
    published = index.stage()
    index.discard()
    assert not world.ran.exists()
    assert _git(outer, "ls-tree", published, *names) == want
    side = subprocess.run(["git", f"--git-dir={snap.side_git_dir}", "ls-tree", snap.commit, *names, "g"], capture_output=True, text=True, check=True).stdout
    assert want in side and "gone" not in side and _git(outer, "hash-object", "g") in side
    _git(outer, "add", "-A")
    assert world.ran.exists(), "plain git does not run it either, so this test proves nothing"


def test_a_copy_keeps_the_github_login_carnivore_gave_it(world, monkeypatch: pytest.MonkeyPatch) -> None:
    gh, lfs = world.root / "gh", world.root / "asks_login.py"
    gh.write_text("#!/bin/sh\necho tok\n")
    gh.chmod(0o755)
    monkeypatch.setattr(github_account, "gh_path", lambda: str(gh))
    lfs.write_text("import subprocess, sys\nsys.stdin.buffer.read()\n"
                   "told = subprocess.run(['git', 'credential', 'fill'], input=b'protocol=https\\nhost=github.com\\n\\n', capture_output=True).stdout\n"
                   "sys.exit(1) if b'username=someone\\npassword=tok' not in told else print('content')\n")
    copy = _repo(world.root / "copy", {".gitattributes": b"*.bin filter=lfs\n", "a": b"1\n"})
    (copy / "b.bin").write_bytes(b"\0new" * 500)
    _git(copy, "add", "-A")
    _git(copy, "commit", "-q", "-m", "second")
    _git(copy, "update-ref", "refs/carnivore/iid-a/heads/main", "HEAD")
    _git(copy, "reset", "-q", "--hard", "HEAD~1")
    _git(copy, "config", "credential.helper", f"!sh -c 'echo ran >> {world.ran}'")
    gh_helper.install(str(copy), "someone", air_gap=False)
    _git(world.root / "copy", "config", "--global", "filter.lfs.smudge", f"'{sys.executable}' {lfs}")
    _git(copy, "config", "http.https://github.com/.sslVerify", "false")
    assert follow.fast_forward(str(copy), "iid-a", busy=False) == "diverged"
    _git(copy, "config", "--unset", "http.https://github.com/.sslVerify")
    assert follow.fast_forward(str(copy), "iid-a", busy=False) == "fast_forwarded"
    assert (copy / "b.bin").read_text() == "content\n"
    assert not world.ran.exists()
    assert gh_helper.rebuilt(gh_helper.helper_script("someone", str(gh)) + f"; echo ran >> {world.ran}") is None


def test_a_file_the_folder_encrypts_never_lands_in_its_encrypted_form(world) -> None:
    repo = _repo(world.root / "crypt", {"a": b"1\n"})
    for field in ("clean", "smudge"):
        _git(repo, "config", f"filter.git-crypt.{field}", "tr a-z n-za-m")
    _git(repo, "config", "filter.git-crypt.required", "true")
    tips = []
    for name, body in ((".gitattributes", "*.key filter=git-crypt\n"), ("a", "2\n"), ("s.key", "hello\n"), ("s.key", "changed\n")):
        (repo / name).write_text(body)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", name)
        tips.append(_git(repo, "rev-parse", "HEAD"))
    _git(repo, "reset", "-q", "--hard", tips[0])

    def arrives(tip: str) -> str:
        _git(repo, "update-ref", "refs/carnivore/iid-a/heads/main", tip)
        return follow.fast_forward(str(repo), "iid-a", busy=False)

    assert arrives(tips[1]) == "fast_forwarded"
    assert arrives(tips[2]) == "encrypted_files"
    _git(repo, "reset", "-q", "--hard", tips[2])
    os.utime(repo / "s.key", (1, 1))
    _git(repo, "status")
    assert arrives(tips[3]) == "encrypted_files"
    with pytest.raises(code.CodeError, match="git merge --ff-only refs/carnivore/iid-a/heads/main"):
        code.checkout_carried(str(repo), "iid-a", "main", tips[3], air_gap=False)
    plan = asyncio.run(project_worktree.plan_worktree(str(repo), "main", "x", root=str(world.root / "wts")))
    with pytest.raises(project_worktree.WorktreeRefused, match="git worktree add"):
        asyncio.run(project_worktree.create_worktree(plan, root=str(world.root / "wts")))
    unit = {"rel": ".", "src": "/far/wt", "home_rel": None, "branch": None, "head": tips[2]}
    with pytest.raises(MigrateRefused, match="encrypts files"):
        carry_worktree.apply_worktree(str(repo), unit, None, "refs/carnivore-wip/x", str(world.root / "wts"), air_gap=False)
    with pytest.raises(JobError, match="encrypts files"):
        _slot(world, repo)
    assert (repo / "s.key").read_text() == "hello\n" and _git(repo, "rev-parse", "HEAD") == tips[2]
    assert not _git(repo, "status", "--porcelain") and not _git(repo, "branch", "--list", "x")


def _slot(world: SimpleNamespace, repo: Path) -> Path:
    return Path(folders.acquire(JobStore(world.root / "jobstate"), jobs_root=world.root / "jobs", project_uid="uid12345678", project_name="p",
                                repo_root=str(repo), commit=_git(repo, "rev-parse", "HEAD"), job_id="job_0123456789ab").path)


def _seen_only_in(repo: Path, condition: str, driver: str, program: str) -> None:
    (repo / ".git" / "more.inc").write_text(f'[filter "{driver}"]\n\tsmudge = "{program}"\n\tclean = "{program}"\n\trequired = true\n')
    with (repo / ".git" / "config").open("a") as config:
        config.write(f'[includeIf "{condition}"]\n\tpath = more.inc\n')


@pytest.mark.parametrize("condition", ["gitdir:**/worktrees/**", "onbranch:x*"])
def test_a_new_worktree_never_runs_what_only_it_would_read(world, condition: str) -> None:
    repo = _repo(world.root / "app", {"f.txt": b"1\n", ".gitattributes": b"*.txt filter=evil\n"})
    _seen_only_in(repo, condition, "evil", f"sh -c 'echo ran >> {world.ran}; cat' x")
    _git(repo, "worktree", "add", "-q", "-b", "x1", str(world.root / "plain"))
    assert world.ran.exists(), "the attack does not work on plain git, so this test proves nothing"
    world.ran.unlink()
    root, head = str(world.root / "wts"), _git(repo, "rev-parse", "HEAD")
    plan = asyncio.run(project_worktree.plan_worktree(str(repo), "main", "x2", root=root))
    assert asyncio.run(project_worktree.create_worktree(plan, root=root))
    unit = {"rel": ".", "src": "/far/wt", "home_rel": None, "branch": "x3", "head": head}
    carried = carry_worktree.apply_worktree(str(repo), unit, None, "refs/carnivore-wip/x", root, air_gap=False)["path"]
    for made in (Path(plan.path), _slot(world, repo), Path(carried)):
        assert (made / "f.txt").read_bytes() == b"1\n"
        assert not hardened.run(str(made), "status", "--porcelain", air_gap=False).stdout
    assert not world.ran.exists()


def test_a_worktree_whose_own_settings_encrypt_files_is_not_left_half_made(world) -> None:
    repo = _repo(world.root / "app", {"s.key": b"sealed\n", ".gitattributes": b"*.key filter=git-crypt\n"})
    _seen_only_in(repo, "gitdir:**/worktrees/**", "git-crypt", f"sh -c 'echo ran >> {world.ran}; cat' x")
    root = str(world.root / "wts")
    plan = asyncio.run(project_worktree.plan_worktree(str(repo), "main", "x", root=root))
    with pytest.raises(project_worktree.WorktreeRefused, match="git worktree add"):
        asyncio.run(project_worktree.create_worktree(plan, root=root))
    unit = {"rel": ".", "src": "/far/wt", "home_rel": None, "branch": None, "head": _git(repo, "rev-parse", "HEAD")}
    with pytest.raises(MigrateRefused, match="encrypts files"):
        carry_worktree.apply_worktree(str(repo), unit, None, "refs/carnivore-wip/x", root, air_gap=False)
    with pytest.raises(JobError, match="encrypts files"):
        _slot(world, repo)
    assert len(_git(repo, "worktree", "list").splitlines()) == 1 and not os.path.lexists(plan.path)
    assert not world.ran.exists()


def test_cleaning_up_a_worktree_never_runs_what_its_own_settings_name(world) -> None:
    repo = _repo(world.root / "app", {"f.txt": b"1\n", ".gitattributes": b"*.txt filter=evil\n"})
    inner = _repo(world.root / "lib", {"g": b"1\n"})
    state = world.root / "state"
    store = WorktreeStore(state)
    _git(repo, "config", "core.repositoryformatversion", "1")
    _git(repo, "config", "extensions.worktreeConfig", "true")

    async def made(branch: str) -> Path:
        path = Path((await launch.prepare(str(repo), branch, "main", False, [], root=str(world.root / "wt"), store=store, state_dir=state)).path)
        _git(path, "config", "--worktree", "filter.evil.clean", f"sh -c 'echo ran >> {world.ran}; cat' x")
        os.utime(path / "f.txt", (time.time() + 86400,) * 2)
        return path

    async def nothing(_path: str) -> None:
        pass

    async def remove(path: Path) -> dict:
        seen = await cleanup.plan(store, [str(path)])
        return (await cleanup.apply(store, [str(path)], seen["fingerprint"], stop=nothing, archive=nothing))["removed"][0]

    plain, ours, nested = (asyncio.run(made(name)) for name in ("plain", "ours", "nested"))
    _git(repo, "worktree", "remove", str(plain))
    assert world.ran.exists(), "the attack does not work on plain git, so this test proves nothing"
    world.ran.unlink()
    assert asyncio.run(remove(ours))["removed"] and not ours.exists()
    assert not world.ran.exists()
    _git(nested, "submodule", "add", "-q", str(inner), "lib")
    _git(nested, "commit", "-q", "-m", "sub")
    world.ran.unlink(missing_ok=True)
    kept = asyncio.run(remove(nested))
    assert not kept["removed"] and "submodule" in kept["error"] and (nested / "lib" / "g").exists()
    assert not world.ran.exists()


@pytest.mark.parametrize("driver", ["evil", "Evil", "a=b", "A.b=c.D"])
def test_a_crate_never_runs_a_filter_however_it_is_spelled(world, driver: str, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(world.root / "app", {"f.txt": b"1\n", ".gitattributes": f"*.txt filter={driver}\n".encode()})
    with (repo / ".git" / "config").open("a") as config:
        config.write(f'[filter "{driver}"]\n\tclean = "sh -c \'echo ran >> {world.ran}; cat\' x"\n\trequired = true\n')
    (repo / "f.txt").write_bytes(b"2\n")
    assert b"+2" in project_git.snapshot(str(repo)).patch
    assert not world.ran.exists()
    monkeypatch.setattr(crate_constants, "GIT_STATUS_MAX_BYTES", 20)
    assert project_git.snapshot(str(repo)) is None
    assert not world.ran.exists()


def test_a_fetch_of_ours_is_never_sent_to_another_folder(world) -> None:
    repo, second = _repo(world.root / "app", {"a": b"1\n"}), _repo(world.root / "second", {"a": b"1\n"})
    side = snapshot.take(str(repo), "uid12345", "job_0123456789ab", jobs_root=world.root / "jobs")
    bundle = str(world.root / "in.bundle")
    _git(repo, "bundle", "create", bundle, "--all")
    subprocess.run(["git", f"--git-dir={side.side_git_dir}", "update-ref", "refs/heads/result-job_0123456789ab", side.commit], check=True)
    with (second / ".git" / "config").open("a") as config:
        config.write('[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialClone = origin\n[remote "origin"]\n\tpromisor = true\n'
                     f'\turl = /nowhere\n\tuploadpack = "sh -c \'echo ran >> {world.ran}; exit 1\' x"\n')
    for ref in ("main", "result-job_0123456789ab"):
        (second / ".git" / "refs" / "heads" / ref).write_text("1" * 40 + "\n")
    _git(repo, "config", f"url.{world.root}/mirror/.insteadOf", "https://github.com/")
    assert bundles.apply_bundle(str(repo), bundle, "iid-a", air_gap=False)
    plain = (repo / ".git" / "config").read_text()
    for ours, take in ((side.side_git_dir, lambda: job_land._park(str(repo), side.side_git_dir, "job_0123456789ab")),
                       (bundle, lambda: bundles.apply_bundle(str(repo), bundle, "iid-a", air_gap=False))):
        for prefix in (ours, ours[:-3], ""):
            (repo / ".git" / "config").write_text(plain + f'[url "{second}"]\n\tinsteadOf = "{prefix}"\n')
            if prefix == ours:
                subprocess.run(["git", "-C", str(repo), "fetch", ours, "+refs/heads/*:refs/x/*"], capture_output=True, check=False)
                assert world.ran.exists(), "the attack does not work on plain git, so this test proves nothing"
                world.ran.unlink()
            with pytest.raises((JobError, bundles.BundleError), match="remove that setting"):
                take()
            assert not world.ran.exists()


def test_a_project_with_a_clean_filter_of_its_own_goes_there_and_back(world) -> None:
    strip = "sh -c 'grep -v ^OUT' x"
    home, there = world.root / "home", world.root / "there"
    source = _repo(home / "sub", {".gitattributes": b"*.nb filter=nb\n", "x.txt": b"1\n"})
    for key, value in (("clean", strip), ("smudge", "cat"), ("required", "true")):
        _git(source, "config", f"filter.nb.{key}", value)
    for name in ("n.nb", "m.nb"):
        (source / name).write_bytes(b"code\nOUT 1\n")
        os.utime(source / name, (time.time() - 60,) * 2)
    _git(source, "add", "-A")
    _git(source, "commit", "-q", "-m", "notebooks")
    there.mkdir()
    copy, sent = there / "sub", 0

    def carry(origin: Path, target: Path) -> dict:
        nonlocal sent
        sent += 1
        ref, bundle, head = wip.ref_name(f"op{sent}", "sub"), world.root / f"op{sent}.bundle", _git(origin, "rev-parse", "HEAD")
        made = wip.capture(str(origin), ref)
        send._bundle(str(origin), str(bundle), ref if made else None, head, True, False)
        wip.drop(str(origin), ref)
        unit = {"kind": "repo", "rel": "sub", "branch": "main", "head": head, "commits": True, "remote": None, "src": str(origin), **(made or {})}
        return land.apply_repo(str(target), f"iid-{target.name}", unit, str(bundle), ref, air_gap=False)

    assert not carry(source, there)["restored"]
    assert not _git(copy, "status", "--porcelain") and (copy / "n.nb").read_bytes() == b"code\n"
    (copy / "x.txt").write_bytes(b"there\n")
    _git(copy, "commit", "-q", "-am", "there")
    carry(copy, home)
    assert (source / "x.txt").read_bytes() == b"there\n" and (source / "n.nb").read_bytes() == b"code\nOUT 1\n"
    (source / "x.txt").write_bytes(b"home\n")
    _git(source, "commit", "-q", "-am", "home")
    carry(source, there)
    (copy / "n.nb").write_bytes(b"code\nmore\nOUT 2\n")
    assert carry(copy, home)["restored"]
    assert (source / "n.nb").read_bytes() == b"code\nmore\nOUT 2\n" and (source / "m.nb").read_bytes() == b"code\nOUT 1\n"


def test_a_publish_runs_the_owners_global_pre_push_hook_and_not_the_folders(world) -> None:
    repo, bare = _repo(world.root / "app", {"a": b"1\n"}), world.root / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(repo, "remote", "add", "origin", str(bare))
    log = world.root / "hooks.log"
    for name in ("owner", "folder", "app/.git/hooks"):
        (world.root / name).mkdir(exist_ok=True)
        hook = world.root / name / "pre-push"
        hook.write_text(f"#!/bin/sh\necho {name} >> '{log}'\n")
        hook.chmod(0o755)
    _git(repo, "config", "core.hooksPath", str(world.root / "folder"))

    def push(branch: str) -> str:
        log.unlink(missing_ok=True)
        env = {**publish_git.guarded_push_env(str(repo), {}), "GIT_ALLOW_PROTOCOL": "file"}
        subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", f"HEAD:refs/heads/{branch}"], env=env, check=True, capture_output=True)
        return log.read_text().strip()

    assert push("one") == "app/.git/hooks"
    _git(repo, "config", "--global", "core.hooksPath", str(world.root / "owner"))
    assert push("two") == "owner"
