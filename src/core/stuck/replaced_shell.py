
from __future__ import annotations

import os

from src.core.background_work.measured import SHELL_SNAPSHOT_MARK
from src.core.stuck import constants as C
from src.core.stuck.follower import program_words


def is_replaced_shell(command: str) -> bool:
    if not (command or "").strip() or SHELL_SNAPSHOT_MARK in command:
        return False
    words = program_words(command)
    if not words:
        return False
    return os.path.basename(words[0]).lstrip("-").lower() not in C.SHELL_PROGRAM_NAMES
