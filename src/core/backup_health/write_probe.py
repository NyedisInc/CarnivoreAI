
from __future__ import annotations

import shlex
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import structlog

from src.core.backup_health import constants as K
from src.core.hosts import tmux_quote

logger = structlog.get_logger()

PROBE_OK, PROBE_FAILED, PROBE_UNKNOWN = "ok", "failed", "unknown"


@dataclass(frozen=True)
class ProbeResult:

    state: str
    detail: str = ""


def _shell_line(path: Path) -> str:
    return f'f={shlex.quote(str(path))}; echo 1 2>/dev/null > "$f"; [ -s "$f" ]; s=$?; rm -f "$f"; exit $s'


def _in_tmux_tree(tmux_path: str, socket: str, path: Path, runner: Callable[..., "subprocess.CompletedProcess[str]"]) -> ProbeResult:
    argv = [tmux_path, "-L", socket, "if-shell", tmux_quote.literal(_shell_line(path)),
            f"display-message -p {K.PROBE_OK_MARK}", f"display-message -p {K.PROBE_FAIL_MARK}"]
    try:
        done = runner(argv, capture_output=True, text=True, timeout=K.PROBE_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return ProbeResult(PROBE_UNKNOWN, f"tmux could not run: {type(exc).__name__}")
    if K.PROBE_OK_MARK in (done.stdout or ""):
        return ProbeResult(PROBE_OK)
    if K.PROBE_FAIL_MARK in (done.stdout or ""):
        return ProbeResult(PROBE_FAILED, "a process under the tmux server could not write a file in the conversation folder")
    return ProbeResult(PROBE_UNKNOWN, f"tmux answered nothing usable (exit {done.returncode})")


def _from_this_process(path: Path) -> ProbeResult:
    try:
        path.write_bytes(b"")
    except PermissionError as exc:
        return ProbeResult(PROBE_FAILED, f"this process could not create a file in the conversation folder: {exc.strerror}")
    except OSError as exc:
        return ProbeResult(PROBE_UNKNOWN, f"conversation folder not usable here: {type(exc).__name__}")
    return ProbeResult(PROBE_OK)


def run_probe(projects_root: Path, socket: Optional[str], *, tmux_path: Optional[str] = None,
              runner: Callable[..., "subprocess.CompletedProcess[str]"] = subprocess.run) -> ProbeResult:
    folder = projects_root / K.PROBE_DIRNAME
    try:
        folder.mkdir(exist_ok=True)
    except PermissionError as exc:
        return ProbeResult(PROBE_FAILED, f"this process could not create the probe folder: {exc.strerror}")
    except OSError as exc:
        return ProbeResult(PROBE_UNKNOWN, f"projects folder not usable: {type(exc).__name__}")
    path = folder / f"{K.PROBE_FILE_PREFIX}{uuid.uuid4().hex}"
    try:
        result = _in_tmux_tree(tmux_path, socket, path, runner) if tmux_path and socket else _from_this_process(path)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("backup_health_probe_cleanup_failed", error_type=type(exc).__name__)
    logger.info("backup_health_write_probe", state=result.state, in_tmux=bool(tmux_path and socket), detail=result.detail)
    return result
