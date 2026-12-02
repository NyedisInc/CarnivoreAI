
from __future__ import annotations

import json
from typing import List

import pytest
import structlog

from src.core.timeline import mapping
from src.core.timeline.context import ExtractContext
from src.core.timeline.extract import extract_line

NEW_TYPES = ("data-flow-records", "data-flow-incomplete", "derived-from")


@pytest.mark.parametrize("record_type", NEW_TYPES)
def test_new_claude_code_types_are_ignored(record_type: str) -> None:
    record = {"type": record_type, "v": 1, "sessionId": "s"}
    assert mapping.classify(mapping.census_key(record)) == mapping.IGNORED_CLASS
    assert extract_line(ExtractContext(conv="c-ignored"), json.dumps(record).encode(), 10) == []


def test_unknown_key_warns_once_per_conversation_across_contexts() -> None:
    raw = json.dumps({"type": "zz-flood-test-kind"}).encode()
    with structlog.testing.capture_logs() as logs:
        events: List[int] = []
        for _ in range(5):
            events.append(len(extract_line(ExtractContext(conv="c-flood-3456"), raw, 10)))
    warnings = [e for e in logs if e.get("event") == "timeline_unmapped_record"]
    assert len(warnings) == 1
    assert events == [1] * 5
