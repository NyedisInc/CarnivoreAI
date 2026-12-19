
from __future__ import annotations

from typing import Iterable

from src.plugins.sdk.catalog_sentence import catalog_sentence

REASON_KEY_PREFIX = "save.offload.reason."
REFUSED_KEY = "save.offload.refused_reasons"
REASON_JOIN = "; "


def reason_sentence(code: str) -> str:
    return catalog_sentence(REASON_KEY_PREFIX + code)


def refusal_detail(codes: Iterable[str]) -> str:
    return catalog_sentence(REFUSED_KEY, reasons=REASON_JOIN.join(reason_sentence(c) for c in codes))
