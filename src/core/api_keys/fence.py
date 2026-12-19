
from __future__ import annotations

import re
from typing import Optional

REASON = "api_key_forbidden"

FENCED: tuple[tuple[str, str], ...] = (
    ("/api/v1/api-keys", "api key management"),
    ("/api/v1/auth/", "sign in, refresh, sign out and authenticator setup"),
    ("/api/v1/mcp-admin/tokens", "mcp client tokens"),
    ("/api/v1/mcp-admin/trusted-proxies", "mcp trusted proxies"),
    ("/api/v1/mcp-admin/agent-tools", "mcp agent tools"),
    ("/api/v1/mcp-admin/settings", "mcp admin settings"),
    ("/api/v1/mcp-admin/channels", "mcp channels"),
    ("/api/v1/config-files", "config files and file browser"),
    ("/api/v1/files/open", "opened files"),
    ("/api/v1/config/import", "config import"),
    ("/api/v1/phone-link", "phone link"),
    ("/api/v1/computers/invites", "computer invites"),
    ("/api/v1/computers/knocks", "computer knocks"),
    ("/api/v1/computers/add", "adding a computer"),
    ("/api/v1/computers/peers", "computer peer management"),
    ("/api/v1/federation/pending-pairs", "pending federation pairs"),
    ("/api/v1/federation/grants", "federation grants"),
    ("/api/v1/federation/key/rotate", "federation key rotation"),
    ("/api/v1/pack/relay-approval", "pack relay approval"),
    ("/api/v1/beast-mode", "beast mode"),
    ("/api/v1/cplug-owner", "third-party plugin switch"),
    ("/api/v1/cplugs/safe-mode", "plugin safe mode"),
    ("/api/v1/cplugs/reviewboard/public", "public review links and their visitors"),
    ("/api/v1/catalog/computer-account", "the computer's carnivore account"),
    ("/api/v1/catalog/auth/signout-all", "signing every client out of carnivore"),
    ("/api/v1/catalog/account/sessions/revoke-others", "revoking the carnivore account's other sessions"),
    ("/api/v1/catalog/account/delete", "deleting the carnivore account"),
    ("/api/v1/pack/interim/confirm", "the owner's interim main confirm"),
    ("/api/v1/cplugs/save/mass-gone/clear", "lifting the backup vault's mass-gone freeze"),
    ("/api/v1/stuck/allow", "the stuck monitor's allow list"),
)

FENCED_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^/api/v1/sessions/[^/]+/spectator-links(?:/|$)"), "session spectator links"),
    (re.compile(r"^/api/v1/sessions/[^/]+/stuck/expected(?:/|$)"), "marking a stuck item expected (and undoing it)"),
)


def _matches(path: str, prefix: str) -> bool:
    if prefix.endswith("/"):
        return path.startswith(prefix)
    return path == prefix or path.startswith(prefix + "/")


def fenced_family(*paths: Optional[str]) -> Optional[str]:
    for path in paths:
        if not path:
            continue
        for prefix, family in FENCED:
            if _matches(path, prefix):
                return family
        for pattern, family in FENCED_PATTERNS:
            if pattern.match(path):
                return family
    return None
