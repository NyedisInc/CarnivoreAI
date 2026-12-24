
from __future__ import annotations

import subprocess
import uuid
from typing import Any, Optional, Tuple

import structlog

from src.core.scrollback_replay import normalize_replay_newlines, with_cursor_restore
from src.core.tmux_backend import exact_pane_target

logger = structlog.get_logger()

PAINT_HISTORY_LINES: int = 500


def capture_history_and_screen(backend: Any) -> Optional[Tuple[bytes, bytes]]:
    run = getattr(backend, "_run_tmux_sync", None)
    if not callable(run):
        return None
    target = exact_pane_target(backend.tmux_session)
    marker = uuid.uuid4().hex
    try:
        code, out, _ = run(
            "display-message", "-p", "-t", target, "#{history_size}", ";",
            "capture-pane", "-p", "-e", "-S", f"-{PAINT_HISTORY_LINES}", "-E", "-1", "-t", target, ";",
            "display-message", "-p", "-t", target, marker + " #{cursor_x} #{cursor_y}", ";",
            "capture-pane", "-p", "-e", "-S", "0", "-t", target,
            check=False,
        )
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        logger.warning("relay_paint_capture_failed", error=str(exc))
        return b"", b""
    size, _, rest = out.partition(b"\n")
    history, found, after = rest.partition(marker.encode())
    if code != 0 or not found:
        return b"", b""
    cursor_line, _, screen = after.partition(b"\n")
    screen = screen.rstrip(b"\r\n")
    if not screen.strip():
        return b"", b""
    try:
        x, y = (int(part) for part in cursor_line.split()[:2])
        cursor: Optional[Tuple[int, int]] = (x, y)
    except ValueError:
        cursor = None
    if size.strip() == b"0":
        history = b""
    return (normalize_replay_newlines(history),
            with_cursor_restore(normalize_replay_newlines(screen), cursor))
