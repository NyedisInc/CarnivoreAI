
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

import structlog

logger = structlog.get_logger()

TAIL_BYTES: int = 16 * 1024 * 1024
_OWNER_PREFIX: bytes = b'{"type":"session-owner"'


def last_owner_uuid(path: Path, *, tail_bytes: int = TAIL_BYTES) -> Optional[str]:
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            start = max(0, size - tail_bytes)
            handle.seek(start)
            data = handle.read()
    except OSError as exc:
        logger.warning("copy_owner_unreadable", error_type=type(exc).__name__)
        return None
    at = len(data)
    while True:
        at = data.rfind(_OWNER_PREFIX, 0, at)
        if at < 0:
            return None
        if at == 0 and start > 0:
            return None
        if at == 0 or data[at - 1:at] == b"\n":
            end = data.find(b"\n", at)
            try:
                value = json.loads(data[at:end if end >= 0 else len(data)]).get("accountUuid")
            except (ValueError, AttributeError):
                continue
            return value if isinstance(value, str) and value else None


def account_uuid(account_id: str) -> Optional[str]:
    from src.config.provider_accounts import profile_dir_for
    from src.core.account_switch import launch_env, session_pin
    from src.core.account_switch.active import find_account
    from src.core.provider_ledger.credentials import claude_identity_path

    try:
        account = find_account(session_pin.all_accounts(launch_env._config_path()), account_id, "claude")
        if account is None:
            return None
        document = json.loads(claude_identity_path(profile_dir_for(account)).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("copy_owner_account_unreadable", error_type=type(exc).__name__)
        return None
    oauth = document.get("oauthAccount") if isinstance(document, dict) else None
    value = oauth.get("accountUuid") if isinstance(oauth, dict) else None
    return value if isinstance(value, str) and value else None


def owner_differs(account_id: str, conversation_id: str, working_dir: Optional[str]) -> Optional[bool]:
    from src.core.bookmarks.errors import TranscriptUnavailable
    from src.core.bookmarks.locate import find_transcript

    try:
        path = find_transcript(conversation_id, working_dir)
    except TranscriptUnavailable:
        return None
    owner, mine = last_owner_uuid(path), account_uuid(account_id)
    return None if owner is None or mine is None else owner != mine


def launch_running_normally(tmux_name: str) -> bool:
    from src.core.attention.registry_index import registry_for_session
    from src.core.attention.registry_record import REG_BUSY, REG_IDLE, REG_SHELL

    record = registry_for_session(tmux_name=tmux_name)
    return bool(record.known and record.status in (REG_BUSY, REG_IDLE, REG_SHELL))
