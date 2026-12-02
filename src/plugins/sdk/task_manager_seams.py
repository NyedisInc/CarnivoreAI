
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Protocol, Tuple

from src.plugins.sdk import ports

UPDATE, FORK, REPLY = "update", "fork", "reply"
OPS = (UPDATE, FORK, REPLY)
GUARD_PREFIX = "taskmanager.write_guard."
SECTION_PREFIX = "taskmanager.guide_section."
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


__all__ = ["FORK", "GUARD_ERRORS", "GUARD_PREFIX", "GuideSection", "OPS", "REPLY", "SECTION_PREFIX", "UPDATE", "WriteCheck", "WriteGuard",
           "guide_sections", "register_guide_section", "register_write_guard", "unregister_guide_section", "unregister_write_guard", "write_guards"]
