
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence

import structlog

from src.core.backup_health import constants as K
from src.core.backup_health import write_probe, write_sessions
from src.core.backup_health.checks import FIRING, OK, UNKNOWN, Verdict

logger = structlog.get_logger()


def _newest_mtime(files: Sequence[Path]) -> Optional[float]:
    newest: Optional[float] = None
    for main in files:
        subagents = main.with_suffix("") / "subagents"
        try:
            candidates = [main, *subagents.glob("*.jsonl")]
        except OSError as exc:
            logger.warning("backup_health_write_check_unreadable", error_type=type(exc).__name__)
            candidates = [main]
        for path in candidates:
            try:
                stamp = path.stat().st_mtime
            except OSError:
                continue
            newest = stamp if newest is None else max(newest, stamp)
    return newest


def _default_find_files(uuid: str) -> List[Path]:
    from src.core.conversation_writers import transcript_paths  # noqa: PLC0415

    return [Path(p) for p in transcript_paths(uuid)]


def _names(names: Sequence[str]) -> str:
    shown = list(names[:K.CONVERSATION_NAMES_SHOWN])
    rest = len(names) - len(shown)
    return ", ".join(shown) + (f" and {rest} more" if rest > 0 else "")


def find_stalled(sessions: Sequence[write_sessions.WorkingSession], now: float,
                 find_files: Callable[[str], Sequence[Path]]) -> tuple:
    stalled: List[str] = []
    missing: List[str] = []
    for session in sessions:
        if now - session.working_since < K.WORKING_MIN_SECONDS:
            continue
        newest = _newest_mtime(find_files(session.conversation))
        if newest is None:
            missing.append(session.name)
        elif now - newest >= K.FILE_QUIET_MIN_SECONDS:
            stalled.append(session.name)
    return stalled, missing


def _stalled_verdict(stalled: List[str], missing: List[str]) -> Verdict:
    params = {"count": len(stalled) + len(missing), "sessions": _names(stalled), "missing": _names(missing)}
    detail = (K.DETAIL_CONVERSATION_STALLED_MISSING if stalled and missing
              else K.DETAIL_CONVERSATION_STALLED if stalled else K.DETAIL_CONVERSATION_MISSING)
    return Verdict(K.KEY_CONVERSATION_NOT_SAVED, FIRING, "error", K.TITLE_CONVERSATION_STALLED, detail, params)


def check_conversation_write(app_state: Any, now: float, *, projects_root: Optional[Path] = None,
                             find_files: Optional[Callable[[str], Sequence[Path]]] = None,
                             probe: Optional[Callable[..., write_probe.ProbeResult]] = None) -> Optional[Verdict]:
    if app_state is None:
        return None
    root = projects_root if projects_root is not None else _projects_root()
    stalled, missing = find_stalled(write_sessions.working_sessions(app_state), now, find_files or _default_find_files)
    result = (probe or _default_probe)(app_state, root)
    if result.state == write_probe.PROBE_FAILED:
        detail = K.DETAIL_CONVERSATION_PROBE_STALLED if stalled or missing else K.DETAIL_CONVERSATION_PROBE
        params = {"count": len(stalled) + len(missing), "sessions": _names([*stalled, *missing])}
        return Verdict(K.KEY_CONVERSATION_NOT_SAVED, FIRING, "error", K.TITLE_CONVERSATION_PROBE, detail, params)
    if stalled or missing:
        return _stalled_verdict(stalled, missing)
    return Verdict(K.KEY_CONVERSATION_NOT_SAVED, UNKNOWN if result.state == write_probe.PROBE_UNKNOWN else OK)


def _projects_root() -> Path:
    from src.core.claude_config.transcript_roots import claude_transcript_roots  # noqa: PLC0415

    return claude_transcript_roots()[0]


def _default_probe(app_state: Any, root: Path) -> write_probe.ProbeResult:
    from src.core.tmux_discovery import resolve_tmux_path  # noqa: PLC0415

    socket = app_state.session_manager.tmux_socket_name()
    return write_probe.run_probe(root, socket, tmux_path=resolve_tmux_path())
