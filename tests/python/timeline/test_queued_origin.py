
from __future__ import annotations

import json
from typing import Any, Dict, Optional

import pytest

from src.core.timeline.context import ExtractContext
from src.core.timeline.extract import extract_line
from src.core.timeline.model import Kind


def _prompt_of(origin: Optional[Dict[str, Any]], prompt: str) -> Dict[str, Any]:
    attachment: Dict[str, Any] = {"type": "queued_command", "prompt": prompt, "commandMode": "prompt"}
    if origin is not None:
        attachment["origin"] = origin
    raw = json.dumps({"type": "attachment", "uuid": "a-1", "timestamp": "2026-11-01T10:00:05.000Z", "attachment": attachment}).encode()
    events = extract_line(ExtractContext(conv="c1"), raw, len(raw) + 1, serial="s")
    return next(e.data for e in events if e.kind is Kind.PROMPT)


@pytest.mark.parametrize("kind,expected", [("peer", "crosstalk"), ("channel", "channel")])
def test_a_queued_delivery_keeps_the_origin_the_harness_recorded(kind: str, expected: str) -> None:
    data = _prompt_of({"kind": kind}, "<cross-session-message from-name=\"x\">hi</cross-session-message>")
    assert (data["origin"], data["origin_source"], data["plain"]) == (expected, "harness", False)


@pytest.mark.parametrize("origin", [None, {"kind": "human"}])
def test_the_owners_own_queued_words_stay_queued(origin: Optional[Dict[str, Any]]) -> None:
    data = _prompt_of(origin, "also fix the footer")
    assert (data["origin"], data["origin_source"], data["plain"]) == ("queued", "harness", True)
