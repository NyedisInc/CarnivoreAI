
from __future__ import annotations

from typing import Any, Optional, Tuple

from src.core.session_startup_gate import SCREEN_TRUST

TITLE: str = "Trust this repository?"
YES_LABEL: str = "Yes, I trust this repository"
LABELS = frozenset({"No, exit", YES_LABEL})
_OPENED_FROM: str = "Opened from "
_NOTES = frozenset({"Files here can run code without asking. Learn more",
                    "Files here can run code without asking. Learn more: https://code.claude.com/docs/en/permissions"})


def is_repository_trust_dialog(dialog: Any) -> bool:
    return (dialog is not None and getattr(dialog, "family", None) == "claude" and getattr(dialog, "startup_kind", None) == SCREEN_TRUST
            and len(dialog.rows) == len(LABELS) and {str(r.label).strip() for r in dialog.rows} == LABELS)


def shown_folders(dialog: Any) -> Optional[Tuple[str, str]]:
    lines = [ln.strip() for ln in str(getattr(dialog, "body", "")).splitlines() if ln.strip()]
    if TITLE not in lines:
        return None
    rest = lines[len(lines) - lines[::-1].index(TITLE):]
    if len(rest) != 5:
        return None
    repository, opened, note, *rows = rest
    if note not in _NOTES or {row.lstrip("❯›>").strip() for row in rows} != LABELS or not opened.startswith(_OPENED_FROM):
        return None
    folder = opened[len(_OPENED_FROM):]
    if any(not path.startswith("/") or "…" in path for path in (repository, folder)):
        return None
    return repository, folder
