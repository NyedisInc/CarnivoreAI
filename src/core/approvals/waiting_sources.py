
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Protocol

import structlog

from src.core.approvals.bounds import fit_text
from src.core.approvals.inbox import Signature

logger = structlog.get_logger()

SOURCE_WAITING: str = "waiting"
TITLE_MAX: int = 400
SLUG_MAX: int = 64


@dataclass(frozen=True)
class WaitingItem:

    kind: str
    id: str
    title: str
    reason: str
    target: str


class WaitingSource(Protocol):

    name: str

    def items(self) -> List[WaitingItem]:
        pass

    def bind(self, changed: Callable[[], None]) -> None:
        pass


class WaitingRegistry:

    def __init__(self, on_change: Callable[[], Any]) -> None:
        self._on_change = on_change
        self._sources: List[WaitingSource] = []

    def add(self, source: WaitingSource) -> None:
        self._sources.append(source)
        source.bind(self._on_change)

    def _all(self) -> List[WaitingItem]:
        out: List[WaitingItem] = []
        for source in self._sources:
            try:
                out += source.items()
            except (AttributeError, KeyError, ValueError, OSError) as exc:
                logger.warning("waiting_source_failed", source=source.name, error_type=type(exc).__name__)
        return out

    def signature(self) -> Signature:
        return frozenset((SOURCE_WAITING, item.id, item.reason) for item in self._all())

    async def items(self) -> List[Dict[str, Any]]:
        return [{"id": i.id, "source": SOURCE_WAITING, "host": "local", "session_id": "", "kind": i.kind[:SLUG_MAX],
                 "title": fit_text(i.title, TITLE_MAX), "reason": i.reason[:SLUG_MAX], "target": i.target[:TITLE_MAX],
                 "question": ""} for i in self._all()]
