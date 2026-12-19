
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from src.core.pipeline import contract as C
from src.core.pipeline import inherit
from src.core.skill_fires import tally as old_tally
from src.core.skill_fires.store import SkillFireStore
from src.core.timeline import shadow_skills as ss
from src.core.timeline.reader_shadow import CLASS_AGREE
from src.core.timeline.shadow_worker import ShadowWorker
from src.core.transcript_contract.lines import parse_range
from tests.python.timeline import shadow_t14e_support as support
from tests.python.timeline.exposure_helpers import append, build_index
from tests.python.timeline.head_support import PARENT
from tests.python.timeline.shadow_t14e_support import CONV, reply, typed
from tests.python.timeline.test_shadow_skills import skill_call


def marker(kind: str, **extra: Any) -> Dict[str, Any]:
    return {"type": kind, "sessionId": CONV, **extra}


def leading_markers() -> List[Dict[str, Any]]:
    return [marker("history-suppression", cause="fork_inherit"), marker("session-owner", via="login"), marker("api-request-route", provider="p")]


def own(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{**r, "sessionId": CONV} for r in records]


def copied(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{**r, "sessionId": CONV, "forkedFrom": {"sessionId": PARENT, "messageUuid": f"u{i}"}} for i, r in enumerate(records)]


def lines_of(records: List[Dict[str, Any]]) -> list:
    data = b"".join(json.dumps(r).encode() + b"\n" for r in records)
    return list(parse_range(data, 0, "claude").lines)


def size_of(records: List[Dict[str, Any]]) -> int:
    return len(b"".join(json.dumps(r).encode() + b"\n" for r in records))


def test_leading_markers_do_not_close_the_head() -> None:
    head = copied([typed(0, "hi"), skill_call(1, "k1", "handoff"), reply(2, msg="a")])
    records = [*leading_markers(), *head, *own([typed(3, "own words")])]
    state, start, end = inherit.advance(C.INHERIT_HEAD, 0, 0, lines_of(records), CONV)
    assert state == C.INHERIT_CLOSED
    assert (start, end) == (size_of(records[:3]), size_of(records[:6]))


def test_markers_before_own_lines_make_no_head() -> None:
    records = [*leading_markers(), *own([typed(0, "own words"), reply(1, msg="a")])]
    assert inherit.advance(C.INHERIT_HEAD, 0, 0, lines_of(records), CONV) == (C.INHERIT_CLOSED, 0, 0)


def test_a_marker_inside_the_copy_run_still_closes_it() -> None:
    head = copied([typed(0, "hi")])
    records = [*leading_markers(), *head, marker("session-owner", via="login"), copied([typed(1, "late")])[0]]
    state, _start, end = inherit.advance(C.INHERIT_HEAD, 0, 0, lines_of(records), CONV)
    assert state == C.INHERIT_CLOSED
    assert end == size_of(records[:4])


def test_the_skill_fire_in_a_marker_led_fork_head_agrees(tmp_path: Path) -> None:
    head = copied([typed(0, "hi"), skill_call(1, "k1", "handoff"), reply(2, msg="a")])
    records = [*leading_markers(), *head, *own([typed(3, "own words"), skill_call(4, "k2", "sme"), reply(5, msg="b")])]
    parent = tmp_path / "projects" / "proj" / f"{CONV}.jsonl"
    append(parent, records)
    state = tmp_path / "state"
    build_index(state, parent)
    store = SkillFireStore(tmp_path / "skills" / "skill_fires.db")
    shadows = support.shadows(tmp_path)
    path = Path(str(parent.resolve()))
    size = ss.begin(path, shadows=shadows)
    old_tally.SkillTallyCache(store=store, home=tmp_path).tally("claude", path)
    worker = ShadowWorker()
    ss.submit(path, store, "ok", size, state_dir=state, shadows=shadows, worker=worker)
    assert worker.drain()
    day = shadows.snapshot()["days"][0]["consumers"][ss.CONSUMER]
    assert day["classes"] == {CLASS_AGREE: 1} and day["skips"] == {}, day
