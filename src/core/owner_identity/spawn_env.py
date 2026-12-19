
from __future__ import annotations

from typing import Dict

from src.core.computers.this_label import this_label
from src.core.owner_identity.names import owner_names
from src.core.product_identity import env_names

OWNER_NAME_SUFFIX, COMPUTER_NAME_SUFFIX = "OWNER_NAME", "COMPUTER_NAME"

MAX_VALUE_LENGTH = 120


def clean_value(raw: str) -> str:
    return "".join(ch for ch in raw if ch.isprintable()).strip()[:MAX_VALUE_LENGTH]


def identity_env() -> Dict[str, str]:
    env: Dict[str, str] = {}
    for suffix, value in ((OWNER_NAME_SUFFIX, owner_names().name), (COMPUTER_NAME_SUFFIX, this_label())):
        cleaned = clean_value(value)
        if cleaned:
            env.update({name: cleaned for name in env_names(suffix)})
    return env
