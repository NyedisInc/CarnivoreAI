
from __future__ import annotations

from typing import Any, Optional


class ReopenNoteTypeError(ValueError):
    pass


def check_interruption_note_on_reopen(value: Any) -> Optional[bool]:
    if value is not None and not isinstance(value, bool):
        raise ReopenNoteTypeError("interruption_note_on_reopen must be a boolean")
    return value
