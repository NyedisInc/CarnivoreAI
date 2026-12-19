
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Literal, Optional

from src.config.provider_accounts import DEFAULT_CLAUDE_CONFIG_DIR, DEFAULT_CODEX_HOME, ProviderAccount
from src.core.provider_ledger import default_login
from src.core.provider_ledger.codex_credentials import CODEX_AUTH_FILE
from src.core.provider_ledger.credentials import claude_identity_path
from src.core.provider_setup.attempts import Attempt

LoginFile = Literal["absent", "no", "yes", "unknown"]


def _file_of(account: ProviderAccount) -> Path:
    if account.provider == "codex":
        return Path(account.codex_home).expanduser() / CODEX_AUTH_FILE
    return claude_identity_path(account.claude_config_dir)


def login_file(account: ProviderAccount) -> LoginFile:
    path = _file_of(account)
    try:
        if not path.exists():
            return "absent"
        found = default_login.codex_login_id(account.codex_home) if account.provider == "codex" else default_login.login_identity(path)
        if found is not None:
            return "yes"
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unknown"
    if account.provider == "codex":
        return "unknown"
    return "no" if isinstance(kept, dict) and not kept.get("oauthAccount") else "unknown"


def landed_since(account: ProviderAccount, attempt: Attempt) -> bool:
    if login_file(account) != "yes" or (account.provider == "claude" and attempt.had_login):
        return False
    try:
        return _file_of(account).stat().st_mtime >= attempt.started_at
    except OSError:
        return False


def shares_folder_with(account: ProviderAccount, others: List[ProviderAccount]) -> Optional[str]:
    mine = default_login.canonical_path(default_login.pointer_of(account))
    same = (o.name for o in others if o.id != account.id and default_login.canonical_path(default_login.pointer_of(o)) == mine)
    return next(same, None) if mine else None


def is_tools_own_folder(account: ProviderAccount) -> bool:
    default = DEFAULT_CODEX_HOME if account.provider == "codex" else DEFAULT_CLAUDE_CONFIG_DIR
    return default_login.canonical_path(default_login.pointer_of(account)) == default_login.canonical_path(default)
