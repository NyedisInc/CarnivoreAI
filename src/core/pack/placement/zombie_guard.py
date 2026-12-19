
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import structlog

from src.config import platform_dirs
from src.core.db import get_meta, set_meta

logger = structlog.get_logger()

COOLDOWN_SECONDS = 3600.0
SUSTAIN_SECONDS = 60.0
PRINT_TIMEOUT = "180s"
AUTH_CHECK_TIMEOUT_S = 5.0

META_LAST_RUN = "zombie_killer_last_run_at"
META_ENABLED = "zombie_killer_enabled"
ENV_ENABLED = "CARNIVORE_ZOMBIE_KILLER"

_SKILL_CANDIDATES = (
    ".agents/skills/zombie-killer/SKILL.md",
    ".gemini/config/skills/zombie-killer/SKILL.md",
)
_AGY_FALLBACKS = (
    ".local/bin/agy",
    "/opt/homebrew/bin/agy",
    "/usr/local/bin/agy",
)


def default_log_path() -> Path:
    return platform_dirs.log_root() / "Carnivore" / "zombie-killer.log"


def find_agy_bin() -> Optional[str]:
    found = shutil.which("agy")
    if found and os.access(found, os.X_OK):
        return found
    home = Path.home()
    for raw in _AGY_FALLBACKS:
        cand = Path(raw) if raw.startswith("/") else home / raw
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return str(cand)
    return None


def is_agy_signed_in(agy_bin: str, *, timeout_s: float = AUTH_CHECK_TIMEOUT_S) -> bool:
    try:
        res = subprocess.run(
            [agy_bin, "login", "--status"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0


def find_skill_path() -> Optional[Path]:
    home = Path.home()
    for rel in _SKILL_CANDIDATES:
        cand = home / rel
        if cand.is_file():
            return cand
    return None


def build_prompt(why: str, skill_path: Optional[Path] = None) -> str:
    reason = why.strip() if why and why.strip() else "CPU over reserve line"
    skill_line = (
        f"Read and strictly follow {skill_path} before taking any action."
        if skill_path is not None
        else "Audit ps/top for confirmed orphaned ppid=1 zombie CPU hogs (detached headless Playwright/Chromium, "
        "stuck audit/test runners, orphaned Blender/ffmpeg/Node/Python workers) and SIGTERM/SIGKILL ONLY confirmed "
        "orphans not inside any live `tmux -L cloude` or `tmux -L carnivore-jobs` pane."
    )
    return (
        f"Carnivore detected sustained pegged CPU on this computer ({reason}). "
        f"{skill_line} "
        "NEVER kill live Carnivore tmux panes or their descendants, Carnivore itself, macOS system daemons, "
        "or interactive desktop apps. If load is purely live work with zero confirmed zombies, kill nothing and exit cleanly."
    )


def _env_disabled() -> bool:
    val = (os.environ.get(ENV_ENABLED) or "").strip().lower()
    return val in ("0", "false", "off", "no")


def _default_spawn(argv: Sequence[str], log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log_file:
        header = f"\n=== zombie-killer auto-trigger {time.strftime('%Y-%m-%dT%H:%M:%S%z')} ===\n".encode("utf-8")
        log_file.write(header)
        log_file.flush()
        return subprocess.Popen(
            list(argv),
            cwd=str(Path.home()),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


class ZombieGuard:

    def __init__(
        self,
        open_db: Callable[[], sqlite3.Connection],
        gauge: Any,
        *,
        cooldown_s: float = COOLDOWN_SECONDS,
        sustain_s: float = SUSTAIN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        agy_finder: Callable[[], Optional[str]] = find_agy_bin,
        auth_checker: Callable[[str], bool] = is_agy_signed_in,
        skill_finder: Callable[[], Optional[Path]] = find_skill_path,
        spawner: Optional[Callable[[Sequence[str], Path], Any]] = None,
        log_path: Optional[Path] = None,
    ) -> None:
        self._open_db = open_db
        self._gauge = gauge
        self._cooldown_s = max(60.0, float(cooldown_s))
        self._sustain_s = max(0.0, float(sustain_s))
        self._clock = clock
        self._wall = wall
        self._agy_finder = agy_finder
        self._auth_checker = auth_checker
        self._skill_finder = skill_finder
        self._spawner = spawner or _default_spawn
        self._log_path = log_path or default_log_path()
        self._pegged_since: Optional[float] = None
        self._last_run_wall: float = 0.0
        self._proc: Any = None

    def _running(self) -> bool:
        if self._proc is None:
            return False
        if self._proc.poll() is None:
            return True
        self._proc = None
        return False

    def _read_db_state(self) -> tuple[bool, float]:
        with closing(self._open_db()) as conn:
            enabled_raw = get_meta(conn, META_ENABLED)
            enabled = (enabled_raw or "1").strip().lower() not in ("0", "false", "off", "no")
            raw_last = get_meta(conn, META_LAST_RUN)
        try:
            last_run = float(raw_last) if raw_last else 0.0
        except ValueError:
            last_run = 0.0
        return enabled, last_run

    def _write_last_run(self, ts: float) -> None:
        with closing(self._open_db()) as conn:
            set_meta(conn, META_LAST_RUN, f"{ts:.3f}")
            conn.commit()

    def _pegged_why(self) -> str:
        try:
            view = self._gauge.view()
            if isinstance(view, dict) and view.get("why"):
                return str(view["why"])
        except Exception:  # noqa: BLE001
            pass
        return "CPU over reserve line"

    def tick(self) -> Optional[int]:
        if _env_disabled() or self._running():
            return None
        if not self._gauge.pegged():
            self._pegged_since = None
            return None
        now_mono = self._clock()
        if self._pegged_since is None:
            self._pegged_since = now_mono
            if self._sustain_s > 0.0:
                return None
        elif now_mono - self._pegged_since < self._sustain_s:
            return None
        try:
            enabled, db_last = self._read_db_state()
        except (sqlite3.Error, OSError) as exc:
            logger.warning("zombie_killer_meta_read_failed", error=type(exc).__name__)
            enabled, db_last = True, 0.0
        if not enabled:
            return None
        wall_now = self._wall()
        last_run = max(db_last, self._last_run_wall)
        if last_run > 0.0 and (wall_now - last_run) < self._cooldown_s:
            return None
        agy_bin = self._agy_finder()
        if not agy_bin:
            return None
        if not self._auth_checker(agy_bin):
            self._pegged_since = None
            logger.warning("zombie_killer_skipped_unauthenticated", agy=agy_bin, home=str(Path.home()))
            return None
        why = self._pegged_why()
        prompt = build_prompt(why, self._skill_finder())
        argv = [agy_bin, "-p", prompt, "--dangerously-skip-permissions", "--print-timeout", PRINT_TIMEOUT]
        self._last_run_wall = wall_now
        self._pegged_since = None
        try:
            self._write_last_run(wall_now)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("zombie_killer_meta_write_failed", error=type(exc).__name__)
        try:
            proc = self._spawner(argv, self._log_path)
            self._proc = proc
            pid = getattr(proc, "pid", None)
            logger.info("zombie_killer_launched", pid=pid, why=why, agy=agy_bin, log=str(self._log_path))
            return pid
        except OSError as exc:
            logger.warning("zombie_killer_spawn_failed", error=type(exc).__name__, detail=str(exc))
            return None
