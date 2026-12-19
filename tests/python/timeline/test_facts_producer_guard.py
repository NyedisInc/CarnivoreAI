
from __future__ import annotations

import ast
import dataclasses
import inspect
from typing import Dict, Set

from src.core.attention.transcript_facts import TranscriptFacts
from src.core.timeline.facts_adapter import facts_from_window

LEGACY_ONLY: Dict[str, str] = {
    "absent": "set only by the legacy reader for a transcript file that does not exist; the fold has no file to miss",
    "shape_problems": "filled by ``with_problems`` (``replace``) from the fold's own shape ledger, not by keyword",
}


def _keywords_passed_to_transcript_facts() -> Set[str]:
    tree = ast.parse(inspect.getsource(facts_from_window))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "TranscriptFacts":
            return {keyword.arg for keyword in node.keywords if keyword.arg}
    raise AssertionError("facts_from_window no longer builds a TranscriptFacts(...) call; update this guard")


def test_every_facts_field_has_a_timeline_producer() -> None:
    produced = _keywords_passed_to_transcript_facts()
    unproduced = sorted(f.name for f in dataclasses.fields(TranscriptFacts) if f.name not in produced and f.name not in LEGACY_ONLY)
    assert unproduced == [], (
        "TranscriptFacts fields the timeline fold never produces (the shadow would count a real mismatch on each): "
        + ", ".join(unproduced) + ". Set them in facts_from_window, or add them to LEGACY_ONLY with a reason."
    )


def test_the_legacy_only_list_names_real_fields_and_no_produced_one() -> None:
    names = {f.name for f in dataclasses.fields(TranscriptFacts)}
    produced = _keywords_passed_to_transcript_facts()
    assert set(LEGACY_ONLY) <= names, sorted(set(LEGACY_ONLY) - names)
    assert not (set(LEGACY_ONLY) & produced), sorted(set(LEGACY_ONLY) & produced)
    assert all(reason.strip() for reason in LEGACY_ONLY.values())
