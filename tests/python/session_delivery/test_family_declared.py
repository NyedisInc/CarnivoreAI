
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from src.config import wrapper_reader
from src.core.session_delivery import input_box
from src.core.sessions import guarded_paste


class _Backend:

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    async def paste_and_submit(self, text: str, gate: Any = None, **kw: Any) -> None:
        self.calls.append(kw)


@pytest.fixture(autouse=True)
def _wrappers(monkeypatch):
    monkeypatch.setattr(wrapper_reader, "configured_wrappers",
                        lambda: [{"id": "claude-skip-permissions", "family": "claude"}, {"id": "claude-chrome", "family": "claude"}])


def _gated(backend: _Backend, agent_type: Optional[str]) -> guarded_paste.GatedBody:
    async def gate() -> None:
        return None

    clean = SimpleNamespace(text="hello", byte_length=5, stripped_count=0)
    return guarded_paste.GatedBody(SimpleNamespace(tmux_session="t", agent_type=agent_type), backend, clean, gate, None, None, None,
                                   False, agent_type)


@pytest.mark.parametrize("agent_type, family", [
    ("claude-skip-permissions", input_box.FAMILY_CLAUDE),
    ("claude-chrome", input_box.FAMILY_CLAUDE),
    ("claude", input_box.FAMILY_CLAUDE),
    ("", input_box.FAMILY_CLAUDE),
    ("codex", input_box.FAMILY_CODEX),
    ("a-wrapper-since-deleted", None),
])
def test_the_declared_family_follows_the_resolved_family(agent_type, family):
    backend = _Backend()
    asyncio.run(guarded_paste.paste_gated(_gated(backend, agent_type), "ses_1"))
    assert backend.calls == [{"family": family}]


def test_a_gate_that_measured_nothing_declares_no_family():
    backend = _Backend()
    asyncio.run(guarded_paste.paste_gated(_gated(backend, None), "ses_1"))
    assert backend.calls == [{}]
