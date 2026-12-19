
from __future__ import annotations

from typing import List

from pydantic import BaseModel


class NewScreenRow(BaseModel):
    """One skeleton. Fields: hash (dedup key); skeleton (placeholders for paths, emails, tokens, numbers); trigger (which
    place the screen fell through); family; first_seen, last_seen (UTC ISO); seen (times filed)."""

    hash: str
    skeleton: str
    trigger: str
    family: str
    first_seen: str
    last_seen: str
    seen: int


class NewScreenList(BaseModel):
    """The route's whole answer. Fields: available (the watcher has started), screens (newest sighting first)."""

    available: bool
    screens: List[NewScreenRow]
