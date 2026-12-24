
from __future__ import annotations

import sqlite3
from typing import Any, Callable, Dict, List, Optional

import structlog

from src.core.federation import peer_fanout
from src.core.hosts.identity import remote_session_id

logger = structlog.get_logger()

PEER_PATH = "/provider-ledger/switch/running/summary"
MAX_ROWS_PER_PEER = 200
_PROVIDERS = ("claude", "codex")
_LIMITS = {"tmux_session": 128, "label": 200, "status": 32, "account_id": 160, "active_account_id": 160}


class RowFieldError(ValueError):
    pass


def _text(raw: Dict[str, Any], key: str, *, required: bool) -> Optional[str]:
    value = raw.get(key)
    if isinstance(value, str) and 0 < len(value) <= _LIMITS[key]:
        return value
    if required:
        raise RowFieldError(key)
    return None


def _owner_key(account_id: str, provider: str, self_id: Optional[str]) -> str:
    if not self_id:
        return account_id
    from src.core.pack.relay import adopt_active

    return adopt_active.sender_key(account_id, provider, self_id) or account_id


def clean_row(raw: Any, host_key: str, host_label: str, self_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    try:
        tmux = _text(raw, "tmux_session", required=True)
        account_id = _text(raw, "account_id", required=True)
        active_id = _text(raw, "active_account_id", required=True)
        provider = raw.get("provider")
        if provider not in _PROVIDERS:
            return None
        name = remote_session_id(host_key, tmux)
    except ValueError:
        return None
    return {
        "session_id": name,
        "tmux_session": name,
        "label": _text(raw, "label", required=False),
        "status": _text(raw, "status", required=False),
        "provider": provider,
        "account_id": _owner_key(account_id, provider, self_id),
        "active_account_id": _owner_key(active_id, provider, self_id),
        "host_label": (host_label or host_key)[:80],
    }


def _self_id() -> Optional[str]:
    from src.core.pack.machines import runtime as machines_runtime

    wired = machines_runtime.wiring()
    return wired.runtime.install_id if wired is not None else None


async def peer_rows(open_db: Callable[[], sqlite3.Connection]) -> List[Dict[str, Any]]:
    try:
        answers = await peer_fanout.ask_peers(PEER_PATH, open_db)
        self_id = _self_id()
    except Exception as exc:  # noqa: BLE001
        logger.info("provider_account_running_peers_unavailable", error=type(exc).__name__)
        return []
    out: List[Dict[str, Any]] = []
    for answer in answers:
        if not isinstance(answer.data, list):
            continue
        for raw in answer.data[:MAX_ROWS_PER_PEER]:
            row = clean_row(raw, answer.host_key, answer.label, self_id)
            if row is not None:
                out.append(row)
    return out
