
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Dict, Optional

import structlog

from src.config import settings
from src.config.provider_account_switch import pointer_field
from src.config.provider_accounts import DEFAULT_CLAUDE_CONFIG_DIR, DEFAULT_CODEX_HOME, ProviderAccount, profile_dir_for
from src.core.account_switch import active as active_mod, profile_setup, shared_links, store
from src.core.pack.relay import codex_target, target_side
from src.core.provider_ledger import accounts_store, codex_credentials, credentials, poller_scan, relay_accounts

logger = structlog.get_logger()

FOLLOWED, ALREADY, OWN_CHOICE, NO_COPY, NOT_READY, UNREADABLE = "followed", "already", "own_choice", "no_copy", "not_ready", "unreadable"
RECORD_NAME = "relay-follow.json"


def _own_login_present(provider: str) -> bool:
    if provider == "codex":
        return codex_credentials.read_codex_credential(DEFAULT_CODEX_HOME) is not None
    return credentials.read_claude_credential(DEFAULT_CLAUDE_CONFIG_DIR) is not None


def _relay_name(provider: str, account_key: str, sender_install_id: str) -> str:
    return (codex_target.codex_relay_profile_name if provider == "codex" else target_side.relay_profile_name)(account_key, sender_install_id)


def sender_key(account_id: str, provider: str, sender_install_id: str) -> Optional[str]:
    prefix = hashlib.sha256(sender_install_id.encode("utf-8")).hexdigest()[:12] + "-"
    suffix = "-relay-codex" if provider == "codex" else "-relay"
    if not (account_id.startswith(prefix) and account_id.endswith(suffix)) or (provider != "codex" and account_id.endswith("-relay-codex")):
        return None
    return account_id[len(prefix):-len(suffix)] or None


def _from_sender(account_id: str, provider: str, sender_install_id: str) -> bool:
    return sender_key(account_id, provider, sender_install_id) is not None


def _record_path() -> Path:
    return Path(settings.get_state_dir()) / "pack" / RECORD_NAME


def _read_record() -> Dict[str, str]:
    try:
        data = json.loads(_record_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}


def _write_record(provider: str, pointer: str) -> None:
    path = _record_path()
    record = _read_record()
    record[provider] = pointer
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("pack_relay_follow_record_unwritable", error=type(exc).__name__)


def _point(path: Path, provider: str, account: ProviderAccount, current: Optional[str]) -> bool:
    if provider == "claude":
        if not profile_setup.setup_done(account):
            return False
        shared_links.ensure_shared_links(profile_dir_for(account), "claude", managed=True)
    pointer = active_mod.pointer_for(account)
    _, now = store.set_active(path, provider, pointer, expect={pointer_field(provider): current})
    if now.active_for(provider) != pointer:
        return False
    if pointer is not None:
        _write_record(provider, pointer)
    return True


def _read_state(provider: str):
    path = Path(settings.auth_config_file).expanduser()
    try:
        before = store.read_switch(path)
        configured = accounts_store.list_accounts(path)
    except (OSError, ValueError, FileNotFoundError):
        return None
    return path, before, relay_accounts.with_relay(poller_scan.with_auto_default(configured))


def adopt(provider: str, account_key: str, sender_install_id: str) -> bool:
    state = _read_state(provider)
    if state is None:
        return False
    path, before, accounts = state
    if active_mod.find_account(accounts, before.active_for(provider), provider) is not None or _own_login_present(provider):
        return False
    name = _relay_name(provider, account_key, sender_install_id)
    account = next((a for a in accounts if a.id == name and a.provider == provider), None)
    if account is None or not _point(path, provider, account, before.active_for(provider)):
        return False
    logger.info("pack_relay_adopted_for_new_sessions", provider=provider, account=account_key)
    return True


def follow(provider: str, account_key: str, sender_install_id: str) -> str:
    state = _read_state(provider)
    if state is None:
        return UNREADABLE
    path, before, accounts = state
    name = _relay_name(provider, account_key, sender_install_id)
    target = next((a for a in accounts if a.id == name and a.provider == provider), None)
    if target is None:
        return NO_COPY
    current_pointer = before.active_for(provider)
    current = active_mod.find_account(accounts, current_pointer, provider)
    if current is not None and current.id == target.id:
        return ALREADY
    if current is None:
        if _own_login_present(provider):
            return OWN_CHOICE
    else:
        if not _from_sender(current.id, provider, sender_install_id):
            return OWN_CHOICE
        recorded = _read_record().get(provider)
        if recorded is not None and recorded != current_pointer:
            return OWN_CHOICE
    if not _point(path, provider, target, current_pointer):
        return NOT_READY
    logger.info("pack_relay_followed_switch", provider=provider, account=account_key)
    return FOLLOWED
