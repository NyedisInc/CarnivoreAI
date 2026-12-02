
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Protocol, Tuple

import structlog

logger = structlog.get_logger()

CAFFEINATE_PATH = "/usr/bin/caffeinate"

SYSTEMD_INHIBIT = "systemd-inhibit"


def keep_awake_binary() -> str:
    if sys.platform == "darwin":
        return CAFFEINATE_PATH
    return shutil.which(SYSTEMD_INHIBIT) or f"/usr/bin/{SYSTEMD_INHIBIT}"


INHIBIT_RUNGS = ("idle:sleep", "idle")

SETTLE_SECONDS = 0.3

REFUSED_REASON = ("sleep blocking was refused: the engine was started from a remote or non-local session, "
                  "run it as the user service or from the desktop session to allow it")


def awake_argv(binary: str, server_pid: int, what: str = INHIBIT_RUNGS[0]) -> List[str]:
    if os.path.basename(binary) == SYSTEMD_INHIBIT:
        return [binary, f"--what={what}", "--who=Carnivore", "--why=a session is kept awake", "--mode=block",
                "tail", f"--pid={server_pid}", "-f", "/dev/null"]
    return [binary, "-i", "-w", str(server_pid)]


class _Popen(Protocol):

    pid: int

    def poll(self) -> Optional[int]: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: Optional[float] = None) -> int: ...


ProcessLauncher = Callable[[List[str]], _Popen]


def _default_launcher(args: List[str]) -> _Popen:
    return subprocess.Popen(  # noqa: S603
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


class MacAwakeGuard:

    def __init__(
        self,
        *,
        server_pid: Optional[int] = None,
        launcher: ProcessLauncher = _default_launcher,
        caffeinate_path: Optional[str] = None,
        settle_seconds: float = SETTLE_SECONDS,
    ) -> None:
        self._server_pid = server_pid if server_pid is not None else os.getpid()
        self._launcher = launcher
        self._caffeinate_path = caffeinate_path or keep_awake_binary()
        self._settle = settle_seconds
        self._proc: Optional[_Popen] = None
        self._wanted = False
        self._what: Optional[str] = None
        self._reason: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        proc = self._proc
        if proc is None:
            return False
        if proc.poll() is not None:
            logger.warning("mac_awake_child_died", pid=proc.pid)
            self._proc = None
            self._what = None
            self._reason = "the inhibitor process exited"
            return False
        return True

    def reconcile(self, keep_awake_count: int) -> None:
        with self._lock:
            want = keep_awake_count > 0
            self._wanted = want
            if want and not self.active:
                self._start()
            elif not want and self.active:
                self._stop()

    @property
    def sleep_blocked(self) -> bool:
        with self._lock:
            return self.active and self._what != "idle"

    def status(self) -> Tuple[str, Optional[str]]:
        with self._lock:
            alive = self.active
            if alive and self._what == "idle":
                return "partial", self._reason
            if alive:
                return "held", None
            if self._wanted:
                return "unavailable", self._reason or "no inhibitor is running"
            return "off", None

    def _settled(self, proc: _Popen) -> bool:
        deadline = time.monotonic() + self._settle
        while True:
            if proc.poll() is not None:
                return False
            if time.monotonic() >= deadline:
                return True
            time.sleep(0.02)

    def _refusal(self, proc: _Popen) -> str:
        text = ""
        stream = getattr(proc, "stderr", None)
        if stream is not None:
            try:
                text = stream.read().decode("utf-8", "replace").strip()
            except (OSError, ValueError):
                text = ""
        return text or f"the inhibitor exited with code {proc.poll()}"

    def _start(self) -> None:
        self._what, self._reason = None, None
        if not Path(self._caffeinate_path).exists():
            logger.warning("mac_awake_caffeinate_missing", path=self._caffeinate_path)
            self._reason = f"{os.path.basename(self._caffeinate_path)} is not installed"
            return
        inhibit = os.path.basename(self._caffeinate_path) == SYSTEMD_INHIBIT
        for rung in (INHIBIT_RUNGS if inhibit else (None,)):
            args = awake_argv(self._caffeinate_path, self._server_pid, *((rung,) if rung else ()))
            try:
                proc = self._launcher(args)
            except OSError as exc:
                logger.warning("mac_awake_start_failed", error=type(exc).__name__)
                self._reason = f"the inhibitor could not be started ({type(exc).__name__})"
                return
            if self._settled(proc):
                self._proc, self._what = proc, rung
                logger.info("mac_awake_started", pid=proc.pid, server_pid=self._server_pid, what=rung)
                return
            detail = self._refusal(proc)
            logger.warning("mac_awake_refused", what=rung, detail=detail[:200])
            denied = "denied" in detail.lower()
            self._reason = REFUSED_REASON if denied else detail

    def _stop(self) -> None:
        proc = self._proc
        if proc is None:
            return
        self._proc = None
        self._what = None
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        except Exception as exc:
            logger.warning("mac_awake_stop_failed", pid=proc.pid, error=type(exc).__name__)
        else:
            logger.info("mac_awake_stopped", pid=proc.pid)


def reconcile_at_boot(guard: MacAwakeGuard, config_path: Path) -> None:
    from src.core.auto_sleep import store

    try:
        config = store.read(config_path)
    except (FileNotFoundError, ValueError) as exc:
        logger.info("mac_awake_boot_no_config", error=type(exc).__name__)
        guard.reconcile(0)
        return
    guard.reconcile(config.mac_awake_demand())
