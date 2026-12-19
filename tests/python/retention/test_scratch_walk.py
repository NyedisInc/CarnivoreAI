
from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import Tuple

import pytest

from src.core.retention import scratch
from src.core.retention import scratch_owner as so
from src.core.retention.errors import PartialClearError, ProtectedPathError
from src.core.retention.paths import RetentionPaths

A = "aaaaaaaa-1111-4111-8111-111111111111"
OLD = time.time() - 48 * 3600


def _fds() -> int:
    return len(os.listdir("/dev/fd"))


def _put(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    os.utime(path, (OLD, OLD))
    return path


@pytest.fixture
def env(tmp_path: Path) -> Tuple[RetentionPaths, Path, Path]:
    root = tmp_path / "claude-501"
    sp = root / "s" / so.folder_id(A) / "scratchpad"
    _put(sp / "a.txt")
    book = so.ConversationBook(frozenset(), frozenset({A}), {})
    paths = RetentionPaths(tmp_path, tmp_path, tmp_path, tmp_path, scratch_root=root, live_sessions=lambda: frozenset(),
                           conversation_book=lambda: book, open_folders=lambda _r: frozenset())
    return paths, sp, _put(tmp_path / "outside" / "precious.txt")


def _clear(paths: RetentionPaths) -> str:
    actions = [a for a in scratch.plan(paths, 24) if a.status == "planned"]
    assert len(actions) == 1
    return scratch.apply(actions[0], paths, 24)


def test_links_hard_links_and_read_only_files_go_without_leaking_descriptors(env) -> None:
    paths, sp, precious = env
    (sp / "to_dir").symlink_to(precious.parent)
    (sp / "to_file").symlink_to(precious)
    (sp / "sub").mkdir()
    (sp / "sub" / "dangling").symlink_to("/nowhere")
    for link in (sp / "to_dir", sp / "to_file", sp / "sub" / "dangling"):
        os.utime(link, (OLD, OLD), follow_symlinks=False)
    os.link(precious, sp / "hard")
    os.chmod(_put(sp / "sub" / "ro.txt"), 0o444)
    before = _fds()
    _clear(paths)
    assert list(sp.iterdir()) == [] and precious.read_text() == "x" and _fds() == before


def test_a_swap_at_any_depth_is_refused_and_the_rest_still_goes(env, monkeypatch) -> None:
    paths, sp, precious = env
    for name in ("one", "two/deep"):
        _put(sp / name / "f")
    done = []

    def swap(path: Path) -> None:
        if path.name in ("one", "deep") and path not in done:
            done.append(path)
            path.rename(path.with_name(path.name + "-moved"))
            path.symlink_to(precious.parent)

    monkeypatch.setattr(scratch, "_before_open", swap)
    before = _fds()
    with pytest.raises(PartialClearError):
        _clear(paths)
    assert len(done) == 2 and precious.exists() and _fds() == before and not (sp / "a.txt").exists()


def test_a_deep_tree_is_walked_and_leaks_no_descriptor(env) -> None:
    paths, sp, _ = env
    fd = os.open(sp, os.O_RDONLY)
    for _ in range(300):
        os.mkdir("d", dir_fd=fd)
        nxt = os.open("d", os.O_RDONLY, dir_fd=fd)
        os.close(fd)
        fd = nxt
    os.close(fd)
    before = _fds()
    failures: list = []
    top = scratch._open_dir(str(sp), None)
    try:
        assert scratch._clear_dir(top, os.fstat(top).st_dev, sp, failures) and not failures
    finally:
        os.close(top)
    assert _fds() == before


def test_a_read_only_folder_is_reported_on_every_pass_until_it_is_writable(env) -> None:
    paths, sp, _ = env
    inner = _put(sp / "ro" / "deep" / "inner")
    _put(sp / "zz")
    os.chmod(sp / "ro" / "deep", 0o555)
    try:
        with pytest.raises(PartialClearError):
            _clear(paths)
        assert inner.exists() and not (sp / "zz").exists()
        with pytest.raises(PartialClearError):
            _clear(paths)
    finally:
        os.chmod(sp / "ro" / "deep", 0o755)
    _clear(paths)
    assert list(sp.iterdir()) == [] and sp.is_dir()


def test_the_device_is_read_from_the_open_folder_not_from_its_name(env, monkeypatch) -> None:
    paths, sp, _ = env
    _put(sp / "mnt" / "share")
    real, inode = os.fstat, os.lstat(sp / "mnt").st_ino

    def fake(fd: int) -> os.stat_result:
        st = real(fd)
        if st.st_ino == inode and stat.S_ISDIR(st.st_mode):
            values = list(st)
            values[2] = 999
            return os.stat_result(values)
        return st

    monkeypatch.setattr(scratch.os, "fstat", fake)
    with pytest.raises(PartialClearError):
        _clear(paths)
    assert (sp / "mnt" / "share").exists()


def test_a_disk_mounted_on_the_scratchpad_itself_keeps_the_folder(env, monkeypatch) -> None:
    paths, sp, _ = env
    action = [a for a in scratch.plan(paths, 24) if a.status == "planned"][0]
    root = paths.scratch_root
    monkeypatch.setattr(scratch, "_device", lambda p: 1 if Path(p) == root else 2)
    kept = scratch.plan(paths, 24)[0]
    assert kept.status == "skipped" and "mounted" in kept.detail
    with pytest.raises(ProtectedPathError):
        scratch.apply(action, paths, 24)
    assert (sp / "a.txt").exists()


@pytest.mark.parametrize("swap_at", ["session", "scratchpad"])
def test_a_session_folder_swapped_for_a_link_before_the_open_is_never_followed(env, monkeypatch, swap_at) -> None:
    paths, sp, precious = env
    mine = _put(precious.parent / "scratchpad" / "mine.txt")
    session = sp.parent
    target = session if swap_at == "session" else sp

    def swap(path: Path) -> None:
        if path == target and not session.is_symlink():
            session.rename(session.with_name("moved"))
            session.symlink_to(precious.parent)

    action = [a for a in scratch.plan(paths, 24) if a.status == "planned"][0]
    monkeypatch.setattr(scratch, "_before_open", swap)
    try:
        scratch.apply(action, paths, 24)
    except (OSError, ProtectedPathError):
        pass
    assert mine.exists() and precious.exists()
    if swap_at == "session":
        assert (session.with_name("moved") / "scratchpad" / "a.txt").exists()
