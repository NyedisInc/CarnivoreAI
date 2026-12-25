
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator, List

import pytest

from src.api import session_listing_push_routes
from src.core.boot import background, quiet_gate
from src.core.pack.skills import scan_cache, secrets_gate
from src.core.pack.skills.scan import scan_root

FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2
NEVER = 3600.0
SOON = 5.0


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    yield
    quiet_gate.disarm()
    scan_cache.configure(None)


def _thread_job(ran: List[object], name: str) -> threading.Thread:

    def job() -> None:
        with quiet_gate.turn_sync() as run:
            ran.append((name, run))

    thread = threading.Thread(target=job, daemon=True)
    thread.start()
    return thread


def test_jobs_wait_for_the_first_list_then_take_one_turn_at_a_time() -> None:
    quiet_gate.arm(bound=NEVER, settle=0.05, turn=NEVER)

    async def scenario() -> List[str]:
        seen: List[str] = []
        release = asyncio.Event()

        async def first() -> None:
            async with quiet_gate.turn():
                seen.append("first in")
                await release.wait()
                seen.append("first out")

        async def second() -> None:
            async with quiet_gate.turn():
                seen.append("second in")

        jobs = [asyncio.create_task(first()), asyncio.create_task(second())]
        await asyncio.sleep(0.15)
        assert seen == [] and not quiet_gate.is_open()
        quiet_gate.list_sent()
        await asyncio.sleep(0.3)
        assert seen == ["first in"] and quiet_gate.is_open()
        release.set()
        await asyncio.wait_for(asyncio.gather(*jobs), SOON)
        return seen

    assert asyncio.run(scenario()) == ["first in", "first out", "second in"]


def test_a_server_nobody_looks_at_opens_by_itself_and_a_stuck_job_is_passed_by() -> None:
    quiet_gate.arm(bound=0.05, settle=NEVER, turn=0.05)
    ran: List[object] = []
    stuck = threading.Event()

    def hog() -> None:
        with quiet_gate.turn_sync():
            stuck.wait(SOON)

    hogging = threading.Thread(target=hog, daemon=True)
    hogging.start()
    try:
        _thread_job(ran, "next").join(SOON)
        assert ran == [("next", True)]
    finally:
        stuck.set()
        hogging.join(SOON)


def test_shutdown_wakes_every_waiting_job_with_no() -> None:
    quiet_gate.arm(bound=NEVER, settle=NEVER)
    ran: List[object] = []
    thread = _thread_job(ran, "thread")

    async def scenario() -> None:
        async def job() -> None:
            async with quiet_gate.turn() as run:
                ran.append(("task", run))

        cancelled = asyncio.create_task(job())
        waiting = asyncio.create_task(job())
        await asyncio.sleep(0.05)
        cancelled.cancel()
        await asyncio.sleep(0)
        quiet_gate.disarm()
        await asyncio.wait_for(waiting, SOON)

    asyncio.run(scenario())
    thread.join(SOON)
    assert sorted(ran) == [("task", False), ("thread", False)]


def test_a_gate_nobody_armed_lets_a_job_run_at_once() -> None:
    ran: List[object] = []
    _thread_job(ran, "now").join(SOON)
    assert ran == [("now", True)] and quiet_gate.is_open()


def test_reading_the_listing_is_what_opens_the_gate() -> None:
    gate = quiet_gate.arm(bound=NEVER, settle=0.01)

    async def snapshot(_max_age: object) -> dict:
        return {"seq": 1}

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(listing_publisher=SimpleNamespace(snapshot=snapshot))))
    assert asyncio.run(session_listing_push_routes.listing_snapshot(request, None)) == {"seq": 1}
    ran: List[object] = []
    _thread_job(ran, "after").join(SOON)
    assert ran == [("after", True)] and gate.is_open


def test_a_refreshed_index_updates_nothing_while_the_first_list_is_being_built(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: List[str] = []

    async def updates() -> None:
        ran.append("updates")

    async def ready() -> None:
        pass

    monkeypatch.setattr(background, "after_refresh_hook", lambda _services: updates)
    monkeypatch.setattr(background, "IndexRefresher", lambda *_a, **_k: SimpleNamespace(start=lambda: None))
    monkeypatch.setattr("src.core.pack.skills.wiring.after_index_refresh", ready)
    cache = SimpleNamespace(after_refresh=None)
    ctx = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()), services=SimpleNamespace(catalog=SimpleNamespace(index_cache=cache)))

    async def scenario() -> None:
        tasks = SimpleNamespace(by_name={"skill_journal": asyncio.create_task(ready())})
        gate = quiet_gate.arm(bound=NEVER, settle=NEVER)
        background._start_auto_update(ctx, tasks)
        await cache.after_refresh()
        assert ran == []
        tasks.by_name["skill_auto_update"].cancel()
        gate.open("test")
        await cache.after_refresh()

    asyncio.run(scenario())
    assert ran == ["updates"]


def _count_scans(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    scanned: List[str] = []
    real = secrets_gate.scan_content

    def spy(path: str, *args: object, **kwargs: object) -> object:
        scanned.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(secrets_gate, "scan_content", spy)
    return scanned


def test_an_unchanged_skill_is_not_scanned_again_and_a_changed_one_always_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "skills"
    (root / "one").mkdir(parents=True)
    page = root / "one" / "SKILL.md"
    clean = "x" * len(FAKE_TOKEN)
    page.write_text(clean)
    scanned = _count_scans(monkeypatch)
    scan_cache.configure(tmp_path / "state")
    assert scan_root(root, "claude").skills["one"].problem is None
    scan_cache.configure(tmp_path / "state")
    assert scan_root(root, "claude").skills["one"].problem is None
    assert scanned == ["SKILL.md"]

    before = page.stat()
    page.write_text(FAKE_TOKEN)
    os.utime(page, ns=(before.st_atime_ns, before.st_mtime_ns))
    for _ in range(2):
        assert scan_root(root, "claude").skills["one"].problem.startswith("credential pattern in SKILL.md")
    assert scanned == ["SKILL.md"] * 3


def test_a_changed_detector_set_or_a_bad_store_scans_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scanned = _count_scans(monkeypatch)
    scan_cache.configure(tmp_path)
    assert secrets_gate.content_problem("a.md", b"hello") is None
    scan_cache.save()
    monkeypatch.setattr(scan_cache, "VERSION", "another detector set")
    scan_cache.configure(tmp_path)
    assert secrets_gate.content_problem("a.md", b"hello") is None
    (tmp_path / scan_cache.FILE_NAME).write_text("not json")
    scan_cache.configure(tmp_path)
    assert secrets_gate.content_problem("a.md", b"hello") is None
    scan_cache.configure(None)
    assert secrets_gate.content_problem("a.md", b"hello") is None
    assert secrets_gate.content_problem("a.md", b"hello") is None
    assert scanned == ["a.md"] * 5


def test_every_module_the_detectors_load_is_part_of_the_version() -> None:
    program = (
        "import sys\nimport src.core.message_model_secrets, src.core.secret_scan\n"
        "print(*(m.__file__ for n, m in sys.modules.items() if n.startswith('src.') and m.__file__), sep='\\n')"
    )
    run = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, check=True, timeout=60)
    loaded = {Path(line).resolve() for line in run.stdout.splitlines()}
    core = Path(scan_cache.__file__).resolve().parents[2]
    unrelated = {core / "__init__.py", core / "dev_tools/__init__.py", core / "dev_tools/git_guard.py"}
    assert core / "message_model_secrets.py" in loaded
    assert loaded - {path.resolve() for path in scan_cache.detector_files()} <= unrelated
