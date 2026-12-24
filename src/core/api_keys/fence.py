
from __future__ import annotations

import re
from typing import Optional

REASON = "api_key_forbidden"

READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

FENCED: tuple[tuple[str, str], ...] = (
    ("/api/v1/api-keys", "api key management"),
    ("/api/v1/auth/", "sign in, refresh, sign out and authenticator setup"),
    ("/api/v1/mcp-admin", "mcp admin"),
    ("/api/v1/config-files", "config files and file browser"),
    ("/api/v1/files/open", "opened files"),
    ("/api/v1/config/import", "config import"),
    ("/api/v1/config/settings", "server settings"),
    ("/api/v1/setup/apply", "setup wizard"),
    ("/api/v1/phone-link", "phone link"),
    ("/api/v1/computers", "computers"),
    ("/api/v1/federation/", "computer pairing and peer routes"),
    ("/api/v1/agent-actions", "owner approvals"),
    ("/api/v1/automation-commands", "the command allow-list"),
    ("/api/v1/pack/relay-approval", "pack relay approval"),
    ("/api/v1/pack/relay-consent", "receiving login copies"),
    ("/api/v1/pack/successors", "the takeover order"),
    ("/api/v1/pack/eligible", "who may take over"),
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


def _under(route: str) -> re.Pattern[str]:
    return re.compile(rf"^/api/v1/{route}(?:/|$)")


FENCED_WRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (_under(r"sessions/[^/]+/dialog"), "answering a permission dialog"),
    (_under("worktrees/setup"), "approving a worktree setup file"),
    (_under(r"swarm/cards/(?:grants|rules|suggestions|[^/]+/(?:done|send-back|column))"), "the owner's swarm card decisions"),
    (re.compile(r"^/api/v1/(?:cplugs/taskmanager|cplugs/huddle)/(?!lists/[^/]+/items/?$)"), "the task manager, where the owner answers"),
    (_under(r"cplugs/reviewboard/boards/[^/]+/(?:rounds|live/send)"), "sending a review round as the owner"),
    (_under(r"swarm/agents/[^/]+/messages"), "speaking to a swarm agent as the owner"),
    (_under("swarm/(?:settings|switch)"), "swarm permission posture and switch"),
    (_under(r"projects/[^/]+/air-gap"), "a project's air gap"),
    (re.compile(r"^/api/v1/pack/(?!(?:jobs|queue|ops|placement|session-placement)(?:/|$))"), "pack settings and logins"),
    (_under("provider-ledger"), "provider logins"),
    (_under("argent"), "argent login, settings and approvals"),
    (_under("ai/(?:connections|routing)"), "ai connections"),
    (_under("hosts"), "ssh computers"),
    (_under(r"cplugs/[^/]+/secrets"), "plugin secrets"),
    (_under("messaging"), "messaging providers and bindings"),
    (_under("notifications/(?:destinations|sync)"), "notification destinations"),
    (_under("push/subscriptions"), "push subscriptions"),
    (_under("launch-profiles"), "launch profiles and resume command prefixes"),
    (re.compile(r"^/api/v1/blueprints(?!/[^/]+/launch(?:/|$))(?:/|$)"), "saved blueprints"),
    (_under("agents/codex/(?:install|setup-profiles|update)"), "codex install and its launch profiles"),
    (_under("swarm/(?:facts|agents/[^/]+/(?:memory|upload-file))"), "a swarm agent's standing memory and files"),
    (_under("cplugs/devwidgetlab"), "widget lab code that runs in the app's page"),
    (_under("skills"), "skills"),
    (_under("mods"), "mods"),
    (_under("catalog"), "the catalog account, installs and publishing"),
)


def _matches(path: str, prefix: str) -> bool:
    if prefix.endswith("/"):
        return path.startswith(prefix)
    return path == prefix or path.startswith(prefix + "/")


def fenced_family(*paths: Optional[str], method: Optional[str] = None) -> Optional[str]:
    reading = method in READ_METHODS
    for path in paths:
        if not path:
            continue
        for prefix, family in FENCED:
            if _matches(path, prefix):
                return family
        for pattern, family in FENCED_PATTERNS:
            if pattern.match(path):
                return family
        for pattern, family in () if reading else FENCED_WRITES:
            if pattern.match(path):
                return family
    return None
