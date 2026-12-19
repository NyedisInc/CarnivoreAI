
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from src.core.subagents import parked_work
from src.core.subagents.tally import SubagentTallyCache
from src.core.timeline import agent_facts, shadow_subagents as sub
from tests.python.timeline import reader_shadow_support as support
from tests.python.timeline.exposure_helpers import CONV
from tests.test_attention_wiring import gathered_file_tiers  # noqa: F401


def test_a_lazy_check_asks_its_source_once_at_first_use() -> None:
    taken = []
    work = SimpleNamespace(state="none", live=0, unmeasured=0, entries=())
    verdict = agent_facts.lazy_parked(lambda: taken.append(1) or work)
    assert taken == []
    assert verdict("a1") is False and verdict("a2") is False and taken == [1]
    assert agent_facts.lazy_parked(lambda: None)("a1") is None


def captured_facts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    support.build(tmp_path, support.parent_records())
    seen: Dict[str, Any] = {}
    monkeypatch.setattr(sub, "begin", lambda conv, *_a, **_k: sub.Snapshot(0, ()))
    monkeypatch.setattr(sub, "submit", lambda *_a, **k: seen.update(k))
    cache = SubagentTallyCache(projects_dir=tmp_path)
    cache.tally("claude", CONV, str(tmp_path), None, support.NOW)
    seen["cache"] = cache
    return seen


def live_work(agent: str) -> parked_work.ParkedWork:
    entry = parked_work.ParkedEntry(agent_id=agent, task_id="t1", kind="shell", started_at=datetime(2026, 1, 1, tzinfo=timezone.utc), live=True)
    return parked_work.ParkedWork(parked_work.PARKED_LIVE, live=1, entries=(entry,))


def test_the_facts_read_the_parked_work_the_watcher_noted_after_the_tally_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = captured_facts(tmp_path, monkeypatch)
    check = seen["facts"].parked_alive
    assert check is not None
    seen["cache"].note_parked(CONV, live_work("a1"))
    assert check("a1") is True and check("a2") is False


def test_nothing_noted_is_not_measured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert captured_facts(tmp_path, monkeypatch)["facts"].parked_alive("a1") is None


def test_a_conversation_whose_parked_read_did_not_apply_is_unmeasured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = captured_facts(tmp_path, monkeypatch)
    seen["cache"].note_parked(CONV, live_work("a1"))
    seen["cache"].note_parked(CONV, None)
    assert seen["facts"].parked_alive("a1") is None


def test_noting_parked_work_for_an_unknown_conversation_is_a_no_op() -> None:
    SubagentTallyCache().note_parked(None, None)
    SubagentTallyCache().note_parked("never-read", live_work("a1"))


def test_the_watcher_notes_its_parked_read_into_the_tally_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime as dt

    from tests.test_attention_wiring import _reader_with_recorded_captures, busy_pair
    from src.core.attention.watcher import WatchTarget

    at = dt.now(timezone.utc)
    reader, _taken = _reader_with_recorded_captures(monkeypatch, {"cloude_a": busy_pair(at=at)})
    answer = parked_work.NOTHING
    noted = []
    monkeypatch.setattr(reader._parked, "read", lambda *a, **k: answer)
    monkeypatch.setattr(reader._subagents, "note_parked", lambda uuid, work: noted.append(work))
    reader(WatchTarget(session_id="ses_a", key="cloude_a@1"), at)
    assert noted == [answer]
