
from __future__ import annotations

GROUP = "deprecated"

DEPRECATED: frozenset[str] = frozenset({
    "cplug_update",
    "item_settings_get",
    "launch_accounts_list",
    "session_git_status",
    "session_interrupt",
})


def is_deprecated(name: str) -> bool:
    return name in DEPRECATED
