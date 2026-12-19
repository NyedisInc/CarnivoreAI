
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

from src.plugins.sdk import ports

UPDATE, FORK, REPLY = "update", "fork", "reply"
OPS = (UPDATE, FORK, REPLY)
GUARD_PREFIX = "taskmanager.write_guard."
SECTION_PREFIX = "taskmanager.guide_section."
CARD_ANSWERER = "taskmanager.card_answerer"
NOT_CLAIMED, NOT_FOUND, ALREADY_ANSWERED, INVALID = "not_claimed", "not_found", "already_answered", "invalid"
ANSWER_REFUSALS = (NOT_CLAIMED, NOT_FOUND, ALREADY_ANSWERED, INVALID)
Claims = Callable[[str], bool]
GUARD_ERRORS = (OSError, ValueError, LookupError, TypeError, RuntimeError)


@dataclass(frozen=True)
class WriteCheck:

    op: str
    item_id: int
    state_before: str
    state_after: Optional[str]
    texts: Tuple[str, ...]
    written: Tuple[str, ...]
    thread: Callable[[], Tuple[str, ...]]


class WriteGuard(Protocol):

    def check(self, write: WriteCheck) -> Optional[str]:
        pass


@dataclass(frozen=True)
class GuideSection:

    plugin: str
    key: str
    title: str
    text: str
    rev: int
    core: bool = False


def register_write_guard(plugin_id: str, guard: WriteGuard) -> None:
    ports.register(GUARD_PREFIX + plugin_id, guard)


def unregister_write_guard(plugin_id: str) -> None:
    ports.unregister(GUARD_PREFIX + plugin_id)


def write_guards() -> List[Tuple[str, WriteGuard]]:
    return [(name[len(GUARD_PREFIX):], guard) for name, guard in ports.named(GUARD_PREFIX)]


def register_guide_section(section: GuideSection) -> None:
    ports.register(SECTION_PREFIX + section.plugin, section)


def unregister_guide_section(plugin_id: str) -> None:
    ports.unregister(SECTION_PREFIX + plugin_id)


def guide_sections() -> List[GuideSection]:
    return [section for _, section in ports.named(SECTION_PREFIX)]


class CardAnswerRefused(Exception):

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


class CardAnswerer(Protocol):

    async def open_questions(self, claims: Claims) -> List[Dict[str, Any]]:
        pass

    async def answer(self, item_id: int, question_id: int, option: str, plugin_id: str, claims: Claims) -> Dict[str, Any]:
        pass


def contains_matcher(patterns: Sequence[str]) -> Claims:
    kept = tuple(p for p in patterns if p)
    return lambda text: bool(kept) and any(p in (text or "") for p in kept)


def register_card_answerer(answerer: CardAnswerer) -> None:
    ports.register(CARD_ANSWERER, answerer)


def unregister_card_answerer() -> None:
    ports.unregister(CARD_ANSWERER)


def card_answerer() -> Optional[CardAnswerer]:
    return ports.get(CARD_ANSWERER)


__all__ = ["ALREADY_ANSWERED", "ANSWER_REFUSALS", "CARD_ANSWERER", "CardAnswerRefused", "CardAnswerer", "Claims", "FORK", "GUARD_ERRORS",
           "GUARD_PREFIX", "GuideSection", "INVALID", "NOT_CLAIMED", "NOT_FOUND", "OPS", "REPLY", "SECTION_PREFIX", "UPDATE", "WriteCheck",
           "WriteGuard", "card_answerer", "contains_matcher", "guide_sections", "register_card_answerer", "register_guide_section",
           "register_write_guard", "unregister_card_answerer", "unregister_guide_section", "unregister_write_guard", "write_guards"]
