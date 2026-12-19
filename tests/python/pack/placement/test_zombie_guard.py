
from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path
from typing import List, Optional, Sequence

import pytest

from src.core.db import get_meta, set_meta
from src.core.pack.placement import zombie_guard


class _FakeGauge:
    def __init__(self, pegged: bool = False, why: str = "busy cores 9.8 over the reserve line 7.0") -> None:
        self._pegged = pegged
        self._why = why

    def pegged(self) -> bool:
        return self._pegged

    def view(self) -> dict:
        return {"pegged": self._pegged, "why": self._why}


class _FakeProc:
    def __init__(self, pid: int, done: bool = False) -> None:
        self.pid = pid
        self._done = done

    def poll(self) -> Optional[int]:
        return 0 if self._done else None


def _make_db(tmp_path: Path):
    db_path = tmp_path / "carnivore.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()

    def open_db() -> sqlite3.Connection:
        c = sqlite3.connect(str(db_path))
        c.row_factory = sqlite3.Row
        return c

    return open_db


def test_zombie_guard_sustain_cooldown_and_restart_persistence(tmp_path: Path) -> None:
    open_db = _make_db(tmp_path)
    gauge = _FakeGauge(pegged=False)
    mono = [100.0]
    wall = [1_800_000_000.0]
    launched: List[Sequence[str]] = []
    procs: List[_FakeProc] = []

    def spawner(argv: Sequence[str], log_path: Path) -> _FakeProc:
        launched.append(list(argv))
        proc = _FakeProc(pid=4200 + len(launched), done=False)
        procs.append(proc)
        return proc

    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# zombie-killer\n", encoding="utf-8")

    guard = zombie_guard.ZombieGuard(
        open_db,
        gauge,
        cooldown_s=3600.0,
        sustain_s=60.0,
        clock=lambda: mono[0],
        wall=lambda: wall[0],
        agy_finder=lambda: "/usr/local/bin/agy",
        auth_checker=lambda _bin: True,
        skill_finder=lambda: skill_file,
        spawner=spawner,
        log_path=tmp_path / "zombie.log",
    )

    assert guard.tick() is None
    assert launched == []

    gauge._pegged = True
    assert guard.tick() is None
    mono[0] += 30.0
    assert guard.tick() is None
    gauge._pegged = False
    assert guard.tick() is None

    gauge._pegged = True
    mono[0] += 10.0
    assert guard.tick() is None
    mono[0] += 59.0
    assert guard.tick() is None
    mono[0] += 2.0
    pid = guard.tick()
    assert pid == 4201
    assert len(launched) == 1
    assert launched[0][0] == "/usr/local/bin/agy"
    assert "-p" in launched[0]
    assert "--dangerously-skip-permissions" in launched[0]
    assert str(skill_file) in launched[0][2]

    mono[0] += 4000.0
    wall[0] += 4000.0
    assert guard.tick() is None
    assert len(launched) == 1

    procs[0]._done = True
    wall[0] = 1_800_000_000.0 + 1800.0
    restarted = zombie_guard.ZombieGuard(
        open_db,
        gauge,
        cooldown_s=3600.0,
        sustain_s=60.0,
        clock=lambda: mono[0],
        wall=lambda: wall[0],
        agy_finder=lambda: "/usr/local/bin/agy",
        auth_checker=lambda _bin: True,
        skill_finder=lambda: skill_file,
        spawner=spawner,
        log_path=tmp_path / "zombie.log",
    )
    assert restarted.tick() is None
    mono[0] += 70.0
    assert restarted.tick() is None
    assert len(launched) == 1

    wall[0] = 1_800_000_000.0 + 3601.0
    assert restarted.tick() == 4202
    assert len(launched) == 2


def test_zombie_guard_respects_disable_switches_and_missing_agy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_db = _make_db(tmp_path)
    gauge = _FakeGauge(pegged=True)
    launched: List[Sequence[str]] = []

    def spawner(argv: Sequence[str], log_path: Path) -> _FakeProc:
        launched.append(list(argv))
        return _FakeProc(pid=99, done=True)

    g_missing = zombie_guard.ZombieGuard(
        open_db, gauge, sustain_s=0.0, agy_finder=lambda: None, spawner=spawner, log_path=tmp_path / "z.log",
    )
    assert g_missing.tick() is None
    assert launched == []

    monkeypatch.setenv(zombie_guard.ENV_ENABLED, "0")
    g_env = zombie_guard.ZombieGuard(
        open_db,
        gauge,
        sustain_s=0.0,
        agy_finder=lambda: "/bin/agy",
        auth_checker=lambda _bin: True,
        spawner=spawner,
        log_path=tmp_path / "z.log",
    )
    assert g_env.tick() is None
    assert launched == []
    monkeypatch.delenv(zombie_guard.ENV_ENABLED, raising=False)

    conn = open_db()
    set_meta(conn, zombie_guard.META_ENABLED, "0")
    conn.commit()
    conn.close()
    assert g_env.tick() is None
    assert launched == []


def test_zombie_guard_skips_and_logs_when_agy_unauthenticated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    open_db = _make_db(tmp_path)
    gauge = _FakeGauge(pegged=True)
    launched: List[Sequence[str]] = []
    warnings: List[tuple[str, dict]] = []

    def spawner(argv: Sequence[str], log_path: Path) -> _FakeProc:
        launched.append(list(argv))
        return _FakeProc(pid=101, done=True)

    monkeypatch.setattr(
        zombie_guard.logger,
        "warning",
        lambda event, **kw: warnings.append((event, kw)),
    )

    guard = zombie_guard.ZombieGuard(
        open_db,
        gauge,
        sustain_s=0.0,
        agy_finder=lambda: "/usr/local/bin/agy",
        auth_checker=lambda _bin: False,
        spawner=spawner,
        log_path=tmp_path / "z.log",
    )
    assert guard.tick() is None
    assert launched == []
    assert any(ev == "zombie_killer_skipped_unauthenticated" and kw.get("agy") == "/usr/local/bin/agy" for ev, kw in warnings)

    conn = open_db()
    assert get_meta(conn, zombie_guard.META_LAST_RUN) is None
    conn.close()


def test_is_agy_signed_in_checks_agy_login_status(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: List[list[str]] = []

    def fake_run_ok(argv, **_kw):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(zombie_guard.subprocess, "run", fake_run_ok)
    assert zombie_guard.is_agy_signed_in("/opt/homebrew/bin/agy") is True
    assert seen == [["/opt/homebrew/bin/agy", "login", "--status"]]

    monkeypatch.setattr(zombie_guard.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 1))
    assert zombie_guard.is_agy_signed_in("/opt/homebrew/bin/agy") is False

    def raise_timeout(argv, **_kw):
        raise subprocess.TimeoutExpired(argv, 5.0)

    monkeypatch.setattr(zombie_guard.subprocess, "run", raise_timeout)
    assert zombie_guard.is_agy_signed_in("/opt/homebrew/bin/agy") is False

    def raise_oserror(_argv, **_kw):
        raise OSError("not executable")

    monkeypatch.setattr(zombie_guard.subprocess, "run", raise_oserror)
    assert zombie_guard.is_agy_signed_in("/opt/homebrew/bin/agy") is False
