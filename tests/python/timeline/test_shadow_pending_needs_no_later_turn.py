
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.core.timeline import extract_moved, shadow_agent_proofs as proofs
from src.core.timeline.reader_shadow import CLASS_REAL
from tests.python.timeline.fold_fixtures import user
from tests.python.timeline.test_shadow_agent_proofs import _build, _day, _pending_parent, _shadow_once


def test_a_call_with_a_later_turn_and_no_settle_comes_out_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract_moved, "settle", lambda scope: None)
    state, parent = _build(tmp_path, _pending_parent() + [user(11, "next prompt", origin={"kind": "human"}, promptSource="typed")])
    day = _day(_shadow_once(tmp_path, state, parent)[0])
    assert proofs.EXCLUDE_PENDING not in day["excluded"], day
    assert day["classes"].get(CLASS_REAL) == 1, day


def test_the_same_call_with_settle_on_is_not_real_either(tmp_path: Path) -> None:
    state, parent = _build(tmp_path, _pending_parent() + [user(11, "next prompt", origin={"kind": "human"}, promptSource="typed")])
    day = _day(_shadow_once(tmp_path, state, parent)[0])
    assert proofs.EXCLUDE_PENDING not in day["excluded"] and CLASS_REAL not in day["classes"], day


@pytest.mark.parametrize("later_turn, pending", [(False, True), (True, False), (None, True)])
def test_pending_launch_asks_for_no_later_turn(later_turn: Any, pending: bool) -> None:
    row = {"end": proofs.OPEN, "agent_id": None, "later_turn": later_turn}
    assert proofs.pending_launch(row) is pending
