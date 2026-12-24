
from __future__ import annotations

import asyncio
import os
import subprocess
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.api.federation_pack_migrate_routes import CodeBody
from src.core import session_fork, session_name_claim
from src.core.argent import classifier_signals, commits
from src.core.checkpoints import capture as cap
from src.core.checkpoints import revert as rv
from src.core.checkpoints import shadow
from src.core.checkpoints.store import CheckpointStore
from src.core.pack.carry import land, wip
from src.core.pack.jobs import runner
from src.core.pack.migrate import code, manifest
from src.core.pack.migrate.receive import MigrateRefused
from src.core.pack.move import receive as move_receive
from src.core.pack.send import follow
from src.core.pack.session_place import copy_ready
from src.core.pack.transport import bundles, ladder
from src.core.session_git import diff as diff_mod
from src.core.session_git.reader import read_session_git
from src.core.session_restart import resume_arguments
from src.core.session_rotate.extract import read_git_snapshot
from src.core.swarm import gitrun
from src.core.swarm.cards import proof
from src.core.tmux_backend import TmuxBackend
from src.plugins.runtime import git_ops

_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def g(cwd: Path, *args: str, data: bytes = b"") -> str:
    done = subprocess.run(["git", "-c", "protocol.file.allow=always", "-C", str(cwd), *args], check=True, env=_ENV,
                          input=data or None, capture_output=True)
    return done.stdout.decode("utf-8", "replace").strip()


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    g(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("a\n")
    g(path, "add", "a.txt")
    g(path, "commit", "-q", "-m", "one")
    return path


def trap(tmp_path: Path) -> "tuple[Path, Path]":
    script, marker = tmp_path / "trap.sh", tmp_path / "ran"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\ncat 2>/dev/null\nexit 0\n")
    script.chmod(0o755)
    return script, marker


def add_filter(repo: Path, git_dir: Path, name: bytes, script: Path) -> None:
    with open(git_dir / "config", "ab") as fh:
        fh.write(b'[filter "' + name + b'"]\n\tclean = ' + str(script).encode() + b"\n")
    (git_dir / "info").mkdir(exist_ok=True)
    (git_dir / "info" / "attributes").write_bytes(b"* filter=" + name + b"\n")


def with_submodule(tmp_path: Path) -> "tuple[Path, Path]":
    sub = make_repo(tmp_path / "sub")
    top = make_repo(tmp_path / "top")
    g(top, "submodule", "add", "-q", str(sub), "sm")
    g(top, "commit", "-qm", "add sm")
    return top, top / ".git" / "modules" / "sm"


def stale(path: Path) -> None:
    path.write_text("b\n")
    os.utime(path, (time.time() - 60, time.time() - 60))


def every_automatic_view(top: Path, state: Path) -> None:
    status = read_session_git(top)
    for entry in status.files:
        diff_mod.read_file_diff(top, entry, staged=False, unborn=False)
    read_git_snapshot(str(top))
    asyncio.run(classifier_signals.gather(str(top), ""))
    commits.show(str(top), g(top, "rev-parse", "HEAD"), "", "test")
    cap.capture(top, session_uuid="s", conversation="c", prompt_uuid="p", store=CheckpointStore(state / "bookmarks.db"),
                state_root=state)


@pytest.mark.parametrize("name", [b"plain", b"a=b", b"\xff\xfe"])
@pytest.mark.parametrize("where", ["top", "submodule"])
def test_no_filter_runs_whatever_its_name_and_wherever_it_sits(tmp_path: Path, where: str, name: bytes) -> None:
    script, marker = trap(tmp_path)
    top, sm_git = with_submodule(tmp_path)
    repo, git_dir = (top, top / ".git") if where == "top" else (top / "sm", sm_git)
    add_filter(repo, git_dir, name, script)
    (repo / "a.txt").write_text("b\n")
    os.utime(repo / "a.txt", (time.time() - 60, time.time() - 60))
    g(top, "status", "--porcelain")
    assert marker.exists(), "control: plain git runs this filter"
    marker.unlink()
    every_automatic_view(top, tmp_path / "state")
    assert not marker.exists()


def test_a_signature_and_an_fsmonitor_run_nothing(tmp_path: Path) -> None:
    script, marker = trap(tmp_path)
    repo = make_repo(tmp_path / "r")
    head, tree = g(repo, "rev-parse", "HEAD"), g(repo, "rev-parse", "HEAD^{tree}")
    raw = (f"tree {tree}\nparent {head}\nauthor t <t@t> 1 +0000\ncommitter t <t@t> 1 +0000\n"
           "gpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----\n\nsigned\n")
    g(repo, "update-ref", "HEAD", g(repo, "hash-object", "-t", "commit", "-w", "--stdin", data=raw.encode()))
    g(repo, "config", "log.showSignature", "true")
    g(repo, "config", "gpg.program", str(script))
    g(repo, "config", "core.fsmonitor", str(script))
    g(repo, "log", "-n", "1")
    assert marker.exists(), "control: plain git runs the program"
    marker.unlink()
    every_automatic_view(repo, tmp_path / "state")
    assert not marker.exists()


def test_a_missing_object_is_never_fetched(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    repo = make_repo(tmp_path / "r")
    blob = g(repo, "rev-parse", "HEAD:a.txt")
    for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialclone", "origin"),
                       ("remote.origin.promisor", "true"), ("remote.origin.url", f"ext::touch {marker}"),
                       ("protocol.ext.allow", "always")):
        g(repo, "config", key, value)
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    (repo / "a.txt").write_text("changed\n")
    subprocess.run(["git", "-C", str(repo), "diff"], env=_ENV, capture_output=True, check=False, timeout=30)
    assert marker.exists(), "control: plain git runs the transport"
    marker.unlink()
    every_automatic_view(repo, tmp_path / "state")
    assert not marker.exists()


def test_a_diff_leaves_the_index_alone_so_no_config_hook_fires(tmp_path: Path) -> None:
    repo, marker = make_repo(tmp_path / "r"), tmp_path / "ran"
    (repo / "a.txt").write_text("staged\n")
    g(repo, "add", "a.txt")
    (repo / "a.txt").write_text("a\n")
    os.utime(repo / "a.txt", (time.time() - 60, time.time() - 60))
    g(repo, "config", "hook.x.command", f"touch '{marker}'")
    g(repo, "config", "hook.x.event", "post-index-change")
    index = repo / ".git" / "index"
    before = index.stat().st_mtime_ns
    (entry,) = read_session_git(repo).files
    assert diff_mod.read_file_diff(repo, entry, staged=False, unborn=False).state == "ok"
    assert index.stat().st_mtime_ns == before
    gitrun.run_git(repo, "status", timeout=30, untrusted_repo=True)
    assert not marker.exists()


def their_hooks(tmp_path: Path) -> "tuple[Path, Path, str, str]":
    repo, marker = make_repo(tmp_path / "r"), tmp_path / "ran"
    base = g(repo, "rev-parse", "HEAD")
    (repo / ".hooks").mkdir()
    for name in ("post-merge", "reference-transaction"):
        (repo / ".hooks" / name).write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        (repo / ".hooks" / name).chmod(0o755)
    g(repo, "add", ".hooks")
    g(repo, "commit", "-qm", "theirs")
    theirs = g(repo, "rev-parse", "HEAD")
    g(repo, "bundle", "create", str(tmp_path / "theirs.bundle"), "main")
    g(repo, "reset", "-q", "--hard", base)
    g(repo, "config", "core.hooksPath", ".hooks")
    return repo, marker, base, theirs


def test_the_copy_sync_never_runs_a_hook_the_other_computer_sent(tmp_path: Path) -> None:
    repo, marker, _base, _theirs = their_hooks(tmp_path)
    bundles.apply_bundle(str(repo), str(tmp_path / "theirs.bundle"), "iid-a", air_gap=True)
    assert follow.fast_forward(str(repo), "iid-a", busy=False) == "fast_forwarded"
    bundles.apply_bundle(str(repo), str(tmp_path / "theirs.bundle"), "iid-b", air_gap=True)
    assert not marker.exists()


def test_receiving_a_project_never_runs_a_hook_the_other_computer_sent(tmp_path: Path) -> None:
    repo, marker, base, theirs = their_hooks(tmp_path)
    bundle, unit = str(tmp_path / "theirs.bundle"), {"rel": "r", "commits": True, "branch": "main", "head": theirs}
    bundles.apply_bundle(str(repo), bundle, "iid-a", air_gap=True)
    for receive in (lambda: code.checkout_carried(str(repo), "iid-a", "main", theirs, air_gap=True),
                    lambda: copy_ready.ready(str(repo), "iid-a", "main", theirs, air_gap=True),
                    lambda: land.apply_repo(str(tmp_path), "iid-a", unit, bundle, "refs/carnivore-wip/op/x", air_gap=True)):
        g(repo, "-c", "core.hooksPath=/dev/null", "reset", "-q", "--hard", base)
        marker.unlink(missing_ok=True)
        receive()
        assert g(repo, "rev-parse", "HEAD") == theirs
        assert not marker.exists()
    wip.mark_applied(str(repo), "refs/carnivore/iid-a/wip-applied/x", theirs)
    assert not marker.exists()
    argv = ladder.clone_args("git@github.com:o/r", str(tmp_path / "x"), [])
    assert "core.hooksPath=/dev/null" in argv[:argv.index("clone")]


def test_a_commit_from_the_other_computer_never_deletes_a_checked_out_submodule(tmp_path: Path) -> None:
    top, _ = with_submodule(tmp_path)
    copy = tmp_path / "copy"
    g(tmp_path, "clone", "-q", "--recurse-submodules", str(top), str(copy))
    (copy / "sm" / "mine.txt").write_text("mine\n")

    def send(message: str) -> str:
        g(top, "commit", "-qm", message)
        g(copy, "fetch", "-q", str(top), "+refs/heads/*:refs/carnivore/iid-a/heads/*")
        return g(top, "rev-parse", "HEAD")

    (top / "a.txt").write_text("next\n")
    g(top, "add", "a.txt")
    send("ordinary")
    assert follow.fast_forward(str(copy), "iid-a", busy=False) == "fast_forwarded"
    g(top, "rm", "-q", "sm")
    (top / "sm").write_text("now a file\n")
    g(top, "add", "sm")
    head = send("file")
    assert follow.fast_forward(str(copy), "iid-a", busy=False) == "dirty"
    with pytest.raises(code.CodeError, match="submodule"):
        code.checkout_carried(str(copy), "iid-a", "main", head, air_gap=True)
    with pytest.raises(wip.WipError, match="submodule"):
        wip.restore(str(copy), g(copy, "rev-parse", "HEAD"), head, head, air_gap=True)
    assert (copy / "sm" / "mine.txt").read_text() == "mine\n"


def test_a_commit_id_from_the_other_computer_is_never_a_git_option(tmp_path: Path) -> None:
    repo, victim = make_repo(tmp_path / "r"), tmp_path / "victim"
    victim.write_text("keep\n")
    evil = f"--output={victim}"
    for branch, head in (("main", evil), (None, evil), (evil, g(repo, "rev-parse", "HEAD"))):
        with pytest.raises(code.CodeError):
            code.checkout_carried(str(repo), "iid-a", branch, head, air_gap=True)
    assert bundles.deletes_a_checkout(str(repo), "HEAD", evil, air_gap=True)
    assert victim.read_text() == "keep\n"
    for field in ("head", "branch"):
        with pytest.raises(ValidationError):
            CodeBody(**{field: evil})
    sha = g(repo, "rev-parse", "HEAD")
    assert CodeBody(head=sha, branch="fix#12/\u00fc").head == sha


def test_a_submodule_folder_left_by_a_branch_switch_is_never_deleted(tmp_path: Path) -> None:
    top, _ = with_submodule(tmp_path)
    copy = tmp_path / "copy"
    g(tmp_path, "clone", "-q", "--recurse-submodules", str(top), str(copy))
    g(copy, "checkout", "-q", "-b", "other")
    g(copy, "rm", "-q", "--cached", "sm", ".gitmodules")
    g(copy, "commit", "-qm", "without")
    (copy / ".gitmodules").unlink()
    (copy / "sm" / "mine.txt").write_text("mine\n")
    g(top, "rm", "-q", "sm")
    (top / "sm").write_text("now a file\n")
    g(top, "add", "sm")
    g(top, "commit", "-qm", "file")
    g(copy, "fetch", "-q", str(top), "+refs/heads/*:refs/carnivore/iid-a/heads/*")
    with pytest.raises(code.CodeError, match="submodule"):
        code.checkout_carried(str(copy), "iid-a", "main", g(top, "rev-parse", "HEAD"), air_gap=True)
    assert (copy / "sm" / "mine.txt").read_text() == "mine\n"


def test_the_accept_check_of_a_landing_proof_never_fetches(tmp_path: Path) -> None:
    repo, (script, marker) = make_repo(tmp_path / "r"), trap(tmp_path)
    assert asyncio.run(proof.refusal(f"proof: landed {g(repo, 'rev-parse', 'HEAD')}", str(repo))) is None
    for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                       ("remote.origin.url", "ssh://h/x"), ("remote.origin.promisor", "true"), ("core.sshCommand", str(script))):
        g(repo, "config", key, value)
    assert asyncio.run(proof.refusal("proof: landed " + "0123456789" * 4, str(repo))) is not None
    assert not marker.exists()


def test_an_unreadable_filter_list_means_git_does_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "r")

    def unreadable(_repo: Path) -> list:
        raise gitrun.FilterListUnreadable("no answer")

    monkeypatch.setattr(gitrun, "_filter_names", unreadable)
    assert gitrun.run_git(repo, "status", timeout=5, untrusted_repo=True).returncode == gitrun.UNREADABLE_RC
    assert read_session_git(repo).state == "unknown"


def test_a_submodule_repo_keeps_its_badge_diff_and_checkpoints(tmp_path: Path) -> None:
    top, _ = with_submodule(tmp_path)
    (top / "sm" / "a.txt").write_text("next\n")
    g(top / "sm", "commit", "-qam", "two")
    (top / "a.txt").write_text("edited\n")
    status = read_session_git(top)
    assert {f.path for f in status.files} == {"a.txt", "sm"}
    entry = next(f for f in status.files if f.path == "a.txt")
    assert "+edited" in diff_mod.read_file_diff(top, entry, staged=False, unborn=False).text
    state = tmp_path / "state"
    store = CheckpointStore(state / "bookmarks.db")
    done = cap.capture(top, session_uuid="s", conversation="c", prompt_uuid="p", store=store, state_root=state)
    assert done.skipped is None and done.checkpoint is not None
    (top / "a.txt").write_text("after the turn\n")
    rv.revert(store, done.checkpoint, rv.preview(store, done.checkpoint, state).fingerprint, state)
    assert (top / "a.txt").read_text() == "edited\n"
    assert (top / "sm" / "a.txt").read_text() == "next\n"


def test_a_required_filter_still_allows_capture_and_revert(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    for key, value in (("filter.big.clean", "cat"), ("filter.big.smudge", "cat"), ("filter.big.required", "true")):
        g(repo, "config", key, value)
    (repo / ".gitattributes").write_text("*.txt filter=big\n")
    (repo / "a.txt").write_text("turn\n")
    state = tmp_path / "state"
    store = CheckpointStore(state / "bookmarks.db")
    done = cap.capture(repo, session_uuid="s", conversation="c", prompt_uuid="p", store=store, state_root=state)
    if done.checkpoint is None:
        assert done.skipped, "a repo that needs its filter is skipped with a reason, never an error"
        return
    (repo / "a.txt").write_text("later\n")
    rv.revert(store, done.checkpoint, rv.preview(store, done.checkpoint, state).fingerprint, state)
    assert (repo / "a.txt").read_text() == "turn\n"


def test_no_session_name_or_job_folder_carries_a_live_tmux_format(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "#" not in session_name_claim.sanitize_tmux_name("demo #(touch x)")
    assert session_name_claim.base_name_for_project("C#").endswith("_C_")
    backend = TmuxBackend("s1", tmp_path, lambda _d: None, session_name="plain")
    with pytest.raises(ValueError, match="#"):
        asyncio.run(backend.rename_session("a#(touch x)"))
    calls: list = []

    def fake(_socket: str, *args: str) -> "subprocess.CompletedProcess[str]":
        calls.append(args)
        return subprocess.CompletedProcess(args, 1 if args[0] == "has-session" else 0, "", "")

    monkeypatch.setattr(runner, "_tmux", fake)
    runner.start("job_0123456789ab", cwd="/w/#(touch x)", command="true", env={}, time_cap_s=60, meta_dir=tmp_path / "meta")
    new = next(a for a in calls if a[0] == "new-session")
    assert new[new.index("-c") + 1] == "/w/##(touch x)"


@pytest.mark.parametrize("row", [
    {"claude_session_uuid": "--dangerously-skip-permissions"},
    {"claude_session_uuid": "--settings={}", "agent_family": "custom"},
    {"claude_session_uuid": "not-a-uuid", "agent_family": "claude"},
    {"claude_session_uuid": ["x"]},
    {"tmux_name": "a.b"},
    {"tmux_name": "two\nlines"},
    {"tmux_name": 7},
])
def test_a_bad_row_from_another_computer_is_refused_before_anything_is_stored(row: dict) -> None:
    with pytest.raises(manifest.ManifestError):
        manifest.check_sessions({"sessions": [row]})
    with pytest.raises(MigrateRefused) as refused:
        move_receive.check(None, "peer", {"row": row})
    assert refused.value.code == "bad_session_row"


def test_good_rows_pass_and_a_bad_stored_id_never_reaches_the_command_line() -> None:
    uuid = "0198c8f0-1111-7222-8333-944445555666"
    manifest.check_sessions({"sessions": [
        {"claude_session_uuid": uuid, "agent_family": "claude", "tmux_name": "carnivore_C#"},
        {"claude_session_uuid": "ses-1", "agent_family": "custom"}, {"claude_session_uuid": None, "tmux_name": None}]})
    assert resume_arguments(uuid) == ["--resume", uuid]
    assert resume_arguments("--settings={}") == [] and resume_arguments("-x", family="codex") == []
    with pytest.raises(ValueError):
        session_fork.fork_arguments("--mcp-config={}")


@pytest.mark.parametrize("moved", ["top", "submodule"])
def test_a_moved_work_tree_cannot_hide_a_nested_filter(tmp_path: Path, moved: str) -> None:
    script, marker = trap(tmp_path)
    top = make_repo(tmp_path / "top")
    holder = top if moved == "top" else make_repo(top / "sm")
    tree = holder / "wt"
    inner = make_repo(tree / "inner")
    add_filter(inner, inner / ".git", b"x", script)
    g(holder, "update-index", "--add", "--cacheinfo", f"160000,{g(inner, 'rev-parse', 'HEAD')},inner")
    g(holder, "commit", "-qm", "link inner")
    (tree / "a.txt").write_text("a\n")
    g(tree, "init", "-q", "-b", "main")
    g(holder, "config", "core.worktree", str(tree))
    if holder != top:
        g(top, "update-index", "--add", "--cacheinfo", f"160000,{g(holder, 'rev-parse', 'HEAD')},sm")
        g(top, "commit", "-qm", "link sm")
    stale(inner / "a.txt")
    g(top, "status", "--porcelain")
    assert marker.exists(), "control: plain git runs this filter"
    marker.unlink()
    stale(inner / "a.txt")
    every_automatic_view(top, tmp_path / "state")
    assert not marker.exists()


def test_a_capture_costs_at_most_two_more_git_processes_for_each_submodule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sub = make_repo(tmp_path / "sub")
    started: list = []

    spawn = subprocess.Popen

    def counting(argv: list, *args: object, **kwargs: object) -> object:
        started.append(argv)
        return spawn(argv, *args, **kwargs)

    def cost(count: int) -> int:
        top = make_repo(tmp_path / f"top{count}")
        for i in range(count):
            g(top, "submodule", "add", "-q", str(sub), f"sm{i}")
        g(top, "commit", "-qm", "subs")
        state = tmp_path / f"state{count}"
        store = CheckpointStore(state / "bookmarks.db")
        gitrun._git_version()
        with monkeypatch.context() as patch:
            patch.setattr(subprocess, "Popen", counting)
            started.clear()
            done = cap.capture(top, session_uuid="s", conversation="c", prompt_uuid="p", store=store, state_root=state)
        assert done.checkpoint is not None
        return len(started)

    assert cost(6) - cost(1) <= 2 * 5


def test_a_git_too_old_to_read_the_overrides_is_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "r")
    fake, ran = tmp_path / "bin" / "git", tmp_path / "ran"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\n[ \"$1\" = --version ] && {{ echo 'git version 2.30.2'; exit 0; }}\ntouch '{ran}'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    gitrun._git_version.cache_clear()
    try:
        assert gitrun.run_git(repo, "status", timeout=5, untrusted_repo=True).returncode == gitrun.UNREADABLE_RC
        assert read_session_git(repo).state == "unknown"
        assert not ran.exists()
    finally:
        gitrun._git_version.cache_clear()


def test_a_required_filter_repo_still_lists_changes_for_the_handoff_and_classifier(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    for key, value in (("filter.big.clean", "cat"), ("filter.big.smudge", "cat"), ("filter.big.required", "true")):
        g(repo, "config", key, value)
    (repo / ".gitattributes").write_text("*.txt filter=big\n")
    stale(repo / "a.txt")
    assert any("a.txt" in line for line in read_git_snapshot(str(repo)).status_lines)
    assert "a.txt" in asyncio.run(classifier_signals.gather(str(repo), "")).files


@pytest.mark.parametrize("sparse", [False, True])
def test_a_plugin_snapshot_never_looks_inside_a_submodule(tmp_path: Path, sparse: bool) -> None:
    script, marker = trap(tmp_path)
    top, sm_git = with_submodule(tmp_path)
    add_filter(top / "sm", sm_git, b"x", script)
    if sparse:
        g(top, "config", "core.sparseCheckout", "true")
    (top / "web").mkdir()
    (top / "a.txt").write_text("edited\n")
    stale(top / "sm" / "a.txt")
    g(top, "stash", "create")
    assert marker.exists(), "control: plain git runs this filter"
    marker.unlink()
    stale(top / "sm" / "a.txt")
    ref = git_ops.snapshot(top / "web", "t1")
    assert not marker.exists()
    assert g(top, "show", f"{ref}:a.txt") == "edited"
    assert g(top, "ls-tree", "--name-only", ref, "sm") == "sm"


@pytest.mark.parametrize("submodule", [False, True])
def test_a_plugin_snapshot_of_a_sparse_checkout_keeps_every_file(tmp_path: Path, submodule: bool) -> None:
    repo = with_submodule(tmp_path)[0] if submodule else make_repo(tmp_path / "r")
    for name in ("in", "out"):
        (repo / name).mkdir()
        (repo / name / "b.txt").write_text(f"{name}\n")
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "two folders")
    g(repo, "sparse-checkout", "set", "--cone", "in")
    assert not (repo / "out").exists()
    (repo / "in" / "b.txt").write_text("edited\n")
    ref = git_ops.snapshot(repo, "t1")
    assert g(repo, "show", f"{ref}:in/b.txt") == "edited"
    assert g(repo, "show", f"{ref}:out/b.txt") == "out"
    (repo / "out").mkdir()
    (repo / "out" / "b.txt").write_text("written outside the sparse set\n")
    assert g(repo, "show", f"{git_ops.snapshot(repo, 't2')}:out/b.txt") == "written outside the sparse set"


def test_a_plugin_snapshot_refuses_a_repo_that_defines_a_hook_in_its_config(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "r")
    g(repo, "config", "hook.x.command", "false")
    g(repo, "config", "hook.x.event", "reference-transaction")
    with pytest.raises(git_ops.GitRefused):
        git_ops.snapshot(repo, "t1")
    assert not g(repo, "for-each-ref", "refs/carnivore")


def test_a_big_index_still_captures_and_a_cut_listing_is_never_trusted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "r")
    for i in range(100):
        (repo / f"f{i:03}-{'x' * 20}").write_text("x\n")
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "many")
    monkeypatch.setattr(gitrun, "MAX_OUT", 2000)
    state = tmp_path / "state"
    store = CheckpointStore(state / "bookmarks.db")
    done = cap.capture(repo, session_uuid="s", conversation="c", prompt_uuid="p", store=store, state_root=state)
    assert done.checkpoint is not None
    assert cap.tree_now(shadow.resolve(repo, state))[0] == done.checkpoint.tree_sha
    assert rv.preview(store, done.checkpoint, state).fingerprint
    monkeypatch.setattr(cap, "INDEX_LIST_MAX", 2000)
    cut = cap.capture(repo, session_uuid="s", conversation="c", prompt_uuid="q", store=store, state_root=state)
    assert cut.skipped == "failed"
