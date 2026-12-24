
from __future__ import annotations

import asyncio
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, List, Set

import pytest

from src.core import project_directory
from src.core.attention import codex_gather, codex_read_cache, fs_event_index
from src.core.claude_transcript_correlate import slugify_project_dir
from src.core.read_caches.one_pass import one_pass
from src.core.session_token_usage import transcript_absence
from src.core.session_token_usage.claude_reader import locate_transcript
from src.core.session_transcript_presence import CONVERSATION_ABSENT, CONVERSATION_PRESENT

HELD = "2629dba5-1111-4222-8333-444455556666"
OTHER = "2629dba5-1111-4222-8333-444455557777"
WORK = "/work/api"


@pytest.fixture(autouse=True)
def clean() -> Iterator[None]:
    transcript_absence.forget_all()
    codex_read_cache.clear()
    yield
    transcript_absence.forget_all()
    codex_read_cache.clear()


def _write(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("{}\n")
    return path


def _live(monkeypatch: pytest.MonkeyPatch, *roots: Path) -> fs_event_index.FsEventIndex:
    index = fs_event_index.FsEventIndex([str(r) for r in roots])
    index.watching, index._watched = True, index.roots
    index._scan()
    index.ready = True
    monkeypatch.setattr(fs_event_index, "current", lambda: index)
    return index


@pytest.fixture
def root(tmp_path: Path) -> Path:
    projects = Path(os.path.realpath(tmp_path)) / "projects"
    for number in range(8):
        (projects / f"-p{number}").mkdir(parents=True)
    _write(projects / "-p5", f"{HELD}.jsonl")
    return projects


def _touched(monkeypatch: pytest.MonkeyPatch, under: Path) -> List[str]:
    seen: List[str] = []
    for name in ("stat", "scandir"):
        real = getattr(os, name)

        def counting(path: Any = ".", *args: Any, _real: Any = real, _name: str = name, **kwargs: Any) -> Any:
            if str(path).startswith(str(under)):
                seen.append(f"{_name} {path}")
            return _real(path, *args, **kwargs)

        monkeypatch.setattr(os, name, counting)
    return seen


def test_a_hit_costs_one_stat_and_a_proven_absence_reads_no_folder(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    _live(monkeypatch, root)
    seen = _touched(monkeypatch, root)
    found = locate_transcript(HELD, projects_dir=root)
    assert (found.outcome, found.path) == (CONVERSATION_PRESENT, root / "-p5" / f"{HELD}.jsonl")
    assert seen == [f"stat {root}/-p5/{HELD}.jsonl"]
    seen.clear()
    gone = locate_transcript(OTHER, projects_dir=root)
    assert gone.outcome == CONVERSATION_ABSENT and OTHER in str(gone.detail)
    assert seen == []
    (root / "-p5" / f"{HELD}.jsonl").unlink()
    assert locate_transcript(HELD, projects_dir=root).outcome == CONVERSATION_ABSENT


def test_a_transcript_not_yet_in_the_index_is_still_found(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    index = _live(monkeypatch, root)
    _write(root / slugify_project_dir(WORK), f"{OTHER}.jsonl")
    assert locate_transcript(OTHER, working_dir=WORK, projects_dir=root).outcome == CONVERSATION_PRESENT
    real, link = root.parent / "real", root.parent / "link"
    real.mkdir()
    link.symlink_to(real)
    linked = "2629dba5-1111-4222-8333-444455559999"
    _write(root / slugify_project_dir(str(real)), f"{linked}.jsonl")
    assert locate_transcript(linked, working_dir=str(link), projects_dir=root).outcome == CONVERSATION_PRESENT
    late = "2629dba5-1111-4222-8333-444455558888"
    _write(root / "-p1", f"{late}.jsonl")
    index.distrust()
    assert locate_transcript(late, projects_dir=root).outcome == CONVERSATION_PRESENT
    index._scan()
    assert index.complete(str(root)), "a new scan proves the map again"
    elsewhere = root.parent / "relay"
    _write(elsewhere / "-x", f"{late}.jsonl")
    assert not index.complete(str(elsewhere))
    assert locate_transcript(late, projects_dir=elsewhere).outcome == CONVERSATION_PRESENT


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a locked folder")
def test_what_the_walk_cannot_see_is_never_called_absent(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    index = _live(monkeypatch, root)
    assert index.complete(str(root))
    locked = root / "-p5"
    locked.chmod(0)
    try:
        index._scan()
        assert not index.complete(str(root))
        assert locate_transcript(HELD, projects_dir=root).unreadable
    finally:
        locked.chmod(0o755)
    index._scan()
    assert index.complete(str(root))
    outside = root.parent / "elsewhere"
    _write(outside, f"{OTHER}.jsonl")
    (root / "-linked").symlink_to(outside, target_is_directory=True)
    index._scan()
    assert not index.complete(str(root))
    assert locate_transcript(OTHER, projects_dir=root).outcome == CONVERSATION_PRESENT


def test_two_copies_keep_the_searchs_order_and_a_resolved_event_path_counts(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    own = _write(root / slugify_project_dir(WORK), f"{OTHER}.jsonl")
    _write(root / "zzz", f"{OTHER}.jsonl")
    _live(monkeypatch, root)
    assert locate_transcript(OTHER, working_dir=WORK, projects_dir=root).path == own
    alias = root.parent / "alias"
    alias.symlink_to(root, target_is_directory=True)
    index = _live(monkeypatch, alias)
    new = "2629dba5-1111-4222-8333-444455559999"
    index._apply(str(_write(root / "-p2", f"{new}.jsonl")))
    assert locate_transcript(new, projects_dir=alias).path == alias / "-p2" / f"{new}.jsonl"


@pytest.mark.asyncio
async def test_a_folder_renamed_into_a_root_is_indexed_by_its_event(tmp_path: Path) -> None:
    base = Path(os.path.realpath(tmp_path))
    projects = base / "projects"
    projects.mkdir()
    _write(base / "stash" / "-restored", f"{HELD}.jsonl")
    index = fs_event_index.FsEventIndex([str(projects)], rescan_seconds=3600)
    task = asyncio.ensure_future(index.run())
    try:
        end = time.monotonic() + 30
        while not index.complete(str(projects)):
            assert time.monotonic() < end, "the first scan never proved the map"
            await asyncio.sleep(0.05)
        os.rename(base / "stash" / "-restored", projects / "-restored")
        while index.lookup(HELD, fs_event_index.CLAUDE) is None:
            assert time.monotonic() < end, "the renamed folder was never walked"
            await asyncio.sleep(0.05)
    finally:
        index.stop()
        await asyncio.wait_for(task, 15)


def _rollout(home: Path, day: str, uuid: str) -> Path:
    return _write(home / "sessions" / "2026" / "10" / day, f"rollout-2026-10-{day}T09-00-00-{uuid}.jsonl")


def test_each_home_gets_its_own_copy_and_one_copied_a_moment_ago_is_found(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    base = Path(os.path.realpath(tmp_path))
    mine, theirs = base / "mine", base / "theirs"
    original = _rollout(theirs, "01", HELD)
    (mine / "sessions").mkdir(parents=True)
    index = _live(monkeypatch, mine / "sessions", theirs / "sessions")
    monkeypatch.setattr(codex_gather, "_walk_sessions", lambda *a: pytest.fail("walked a home the index knows"))
    assert codex_gather.rollout_path_in_sessions(str(mine), HELD) is None
    copy = mine / original.relative_to(theirs)
    copy.parent.mkdir(parents=True)
    copy.write_bytes(original.read_bytes())
    assert codex_gather.rollout_path_in_sessions(str(mine), HELD) == str(copy)
    index._apply(str(copy))
    later = _rollout(theirs, "03", HELD)
    index._apply(str(later))
    assert codex_gather.rollout_path_in_sessions(str(mine), HELD) == str(copy)
    copy.unlink()
    assert codex_gather.rollout_path_in_sessions(str(mine), HELD) is None


def test_without_an_index_the_lookups_of_a_pass_share_one_listing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = Path(os.path.realpath(tmp_path)) / "codex"
    for day in ("01", "02", "03"):
        _rollout(home, day, HELD)
    monkeypatch.setattr(fs_event_index, "current", lambda: None)
    seen = _touched(monkeypatch, home)
    for number in range(5):
        assert codex_gather.rollout_path_in_sessions(str(home), f"019a1b2c-3d4e-5f60-7182-93a4b5c6d70{number}") is None
    assert len([line for line in seen if line.startswith("scandir")]) == 6
    time.sleep(0.01)
    new = _rollout(home, "03", OTHER)
    assert codex_gather.rollout_path_in_sessions(str(home), OTHER) == str(new)
    assert codex_gather.rollout_path_in_sessions(str(home), HELD).endswith(f"03T09-00-00-{HELD}.jsonl")


def test_one_pass_measures_the_folders_once_however_long_it_takes(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setattr(fs_event_index, "current", lambda: None)
    ticks = [0.0]

    def clock() -> float:
        ticks[0] += 10.0
        return ticks[0]

    monkeypatch.setattr(transcript_absence, "_clock", clock)
    for folder in [root, *root.iterdir()]:
        os.utime(folder, ns=(time.time_ns() - 10_000_000_000,) * 2)
    seen = _touched(monkeypatch, root)
    with one_pass():
        assert locate_transcript(HELD, projects_dir=root).outcome == CONVERSATION_PRESENT
        seen.clear()
        assert locate_transcript(HELD, projects_dir=root).outcome == CONVERSATION_PRESENT
    assert not [line for line in seen if line.endswith("-p0")], seen


def test_the_nesting_check_resolves_the_folders_once_while_the_project_list_stands(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    base = Path(os.path.realpath(tmp_path))
    paths = {"1": str(base / "fleet"), "2": str(base / "fleet" / "docker")}
    resolved: List[str] = []
    real = project_directory._real_all
    monkeypatch.setattr(project_directory, "_real_all", lambda paths: resolved.extend(paths) or real(paths))
    first = project_directory.enclosing_projects(paths)
    first["2"].append("changed by a caller")
    assert project_directory.enclosing_projects(dict(paths)) == {"2": ["1"]} and len(resolved) == 2
    grown = {**paths, "3": str(base / "fleet" / "docker" / "api")}
    assert project_directory.enclosing_projects(grown)["3"] == ["2", "1"] and len(resolved) == 5
    monkeypatch.setattr(project_directory, "ENCLOSING_REUSE_SECONDS", 0.0)
    project_directory.enclosing_projects(grown)
    assert len(resolved) == 8


async def _until(predicate: Callable[[], Any], what: str, seconds: float = 30.0) -> None:
    end = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < end, what
        await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_a_home_that_appears_later_is_searched_until_a_scan_has_proved_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    base = Path(os.path.realpath(tmp_path))
    late = base / "late"
    held = _rollout(late, "01", HELD)
    first = base / "first" / "sessions"
    first.mkdir(parents=True)
    index = fs_event_index.FsEventIndex([str(first)], roots_source=lambda: [str(first), str(late / "sessions")])
    index.ready = True
    monkeypatch.setattr(fs_event_index, "current", lambda: index)
    during: List[Any] = []

    def scan() -> None:
        during.append((index.covers(str(late / "sessions")), codex_gather.rollout_path_in_sessions(str(late), HELD)))
        index.stop()

    monkeypatch.setattr(index, "_scan", scan)
    await asyncio.wait_for(index._rescan_loop(), 30)
    assert during == [(True, str(held))]


@pytest.mark.asyncio
async def test_a_full_thread_pool_delays_no_event_and_a_waiting_folder_proves_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    projects = Path(os.path.realpath(tmp_path)) / "projects"
    (projects / "-p1").mkdir(parents=True)
    index = fs_event_index.FsEventIndex([str(projects)], rescan_seconds=3600)
    monkeypatch.setattr(fs_event_index, "current", lambda: index)
    told: Set[str] = set()
    index.subscribe(told.update)
    pool_free, walk_may_start = threading.Event(), threading.Event()
    absorb = index._absorb

    def slow_walk(folder: str) -> None:
        if folder.endswith("-new"):
            walk_may_start.wait(60)
        absorb(folder)

    monkeypatch.setattr(index, "_absorb", slow_walk)
    task = asyncio.ensure_future(index.run())
    try:
        await _until(lambda: index.complete(str(projects)), "the first scan never proved the map")
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        busy = loop.run_in_executor(None, pool_free.wait, 120)
        (projects / "-new").mkdir()
        await _until(lambda: str(projects / "-new") in told, "nobody was told of the new folder")
        assert not index.complete(str(projects))
        _write(projects / "-p1", f"{OTHER}.jsonl")
        assert locate_transcript(OTHER, projects_dir=projects).outcome == CONVERSATION_PRESENT
        walk_may_start.set()
        await _until(lambda: index.paths(OTHER, fs_event_index.CLAUDE), "the next batch waited for the pool")
        assert index.complete(str(projects)) and not busy.done()
    finally:
        walk_may_start.set()
        pool_free.set()
        index.stop()
        await asyncio.wait_for(task, 15)


def test_a_root_linked_to_another_root_proves_nothing(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    linked = root.parent / "account-projects"
    linked.symlink_to(root, target_is_directory=True)
    index = _live(monkeypatch, root, linked)
    index._apply(str(_write(root / "-p2", f"{OTHER}.jsonl")))
    assert index.complete(str(root)) and not index.complete(str(linked))
    assert locate_transcript(OTHER, projects_dir=linked).outcome == CONVERSATION_PRESENT


def test_a_copy_is_not_lost_with_another_homes_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    base = Path(os.path.realpath(tmp_path))
    mine, theirs = base / "mine", base / "theirs"
    own, newer = _rollout(mine, "01", HELD), _rollout(theirs, "03", HELD)
    index = fs_event_index.FsEventIndex([str(mine / "sessions"), str(theirs / "sessions")])
    walk = index._walk

    def walk_then_event(seen: Any, known: Any) -> None:
        walk(seen, known)
        index._apply(str(newer))

    monkeypatch.setattr(index, "_walk", walk_then_event)
    index.watching, index._watched = True, index.roots
    index._scan()
    index.ready = True
    monkeypatch.setattr(fs_event_index, "current", lambda: index)
    assert index.complete(str(mine / "sessions"))
    assert codex_gather.rollout_path_in_sessions(str(mine), HELD) == str(own)
    newer.unlink()
    index._apply(str(newer))
    assert codex_gather.rollout_path_in_sessions(str(mine), HELD) == str(own)
    assert codex_gather.rollout_path_in_sessions(str(theirs), HELD) is None


@pytest.mark.asyncio
async def test_a_stream_that_cannot_start_asks_for_no_extra_scan(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    import watchfiles

    async def refused(*roots: str, **options: Any) -> AsyncIterator[Any]:
        raise OSError("file watch limit reached")
        yield

    monkeypatch.setattr(watchfiles, "awatch", refused)
    index = fs_event_index.FsEventIndex([str(root)])
    with pytest.raises(OSError, match="watch limit"):
        await index._watch_once((str(root),))
    assert not index.watching and not index._rescan_now.is_set()
    await asyncio.sleep(0.05)
