
from __future__ import annotations

from typing import Callable, List, Optional, Sequence

import structlog

from src.config.mcp_launch import (CHANNEL_PLUGIN_SPEC, CLAUDE_CHANNELS_FLAG, CLAUDE_DEV_CHANNELS_FLAG, LAUNCH_DEV, LAUNCH_PLUGIN,
                                   SERVER_NAME)
from src.core.claude_resume_argv import SHARED_TABLE_MAX_AGE_SECONDS, ProcessRow, find_claude_commands_in_tree, list_process_table
from src.core.tmux_session_pane_pid import probe_session_pane_pid

logger = structlog.get_logger()

PROBE_TIMEOUT_S = 5.0
PLUGIN_TOKEN = f"{CLAUDE_CHANNELS_FLAG}=plugin:{CHANNEL_PLUGIN_SPEC}"
DEV_TOKEN = f"{CLAUDE_DEV_CHANNELS_FLAG}=server:{SERVER_NAME}"


def kind_of(commands: Sequence[str]) -> Optional[str]:
    tokens: List[str] = [t for c in commands for t in c.split()]
    if PLUGIN_TOKEN in tokens:
        return LAUNCH_PLUGIN
    return LAUNCH_DEV if DEV_TOKEN in tokens else None


def launch_from_pane(tmux_name: str, socket: str, *,
                     pane_pid: Callable[..., Optional[int]] = probe_session_pane_pid,
                     table: Callable[..., Optional[List[ProcessRow]]] = list_process_table) -> Optional[str]:
    pid = pane_pid(tmux_name, socket=socket)
    if pid is None:
        return None
    rows = table(PROBE_TIMEOUT_S, max_age=SHARED_TABLE_MAX_AGE_SECONDS)
    if rows is None:
        return None
    kind = kind_of(find_claude_commands_in_tree(pid, rows))
    logger.info("mcp_channel_launch_read", tmux_session=tmux_name, launch=kind)
    return kind
