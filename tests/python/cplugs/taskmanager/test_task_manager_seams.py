
from __future__ import annotations

from contextlib import closing
from typing import Iterator, List, Optional

import pytest
import structlog

from src.plugins.sdk import task_manager_seams as seams
from src.plugins.taskmanager import guide_rev, owner_guards
from src.plugins.taskmanager.cards import state_log
from src.plugins.taskmanager.rules import TaskManagerInvalid
from tests.python.cplugs.taskmanager.test_task_manager_mcp import call, huddle_store, manager  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_owner_guards import _item, _reply, _review
from tests.python.cplugs.taskmanager.review_text import REVIEW_TEXT

PLUGIN = "fakeguard"
REASON = "the fake rule says no"


class FakeGuard:

    def __init__(self, reason: Optional[str] = REASON, raises: Optional[BaseException] = None) -> None:
        self.reason, self.raises, self.asked = reason, raises, []  # type: ignore[var-annotated]

    def check(self, write: seams.WriteCheck) -> Optional[str]:
        self.asked.append(write)
        if self.raises is not None:
            raise self.raises
        return self.reason


@pytest.fixture(autouse=True)
def clean_registry() -> Iterator[None]:
    seams.unregister_write_guard(PLUGIN)
    seams.unregister_guide_section(PLUGIN)
    yield
    seams.unregister_write_guard(PLUGIN)
    seams.unregister_guide_section(PLUGIN)


def _in_review(manager) -> tuple:
    store, item = _item(manager)
    assert _review(manager, item)[0]
    return store, item




def test_with_no_guard_registered_nothing_is_refused(manager):
    assert seams.write_guards() == []
    store, item = _item(manager, "anything at all")
    assert _review(manager, item)[0]
    assert store.update(item, actor="claude", review_fields={"review_summary": "noted"})["review_summary"] == "noted"


def test_a_guard_reason_refuses_the_move_to_review_and_the_write_rolls_back(manager):
    seams.register_write_guard(PLUGIN, FakeGuard())
    store, item = _item(manager)
    with pytest.raises(TaskManagerInvalid, match=REASON):
        store.update(item, actor="claude", state="review", review_fields={"review_description": "all done"})
    after = store.item(item)
    assert after["state"] == "open" and not after.get("review_description")
    ok, text = _review(manager, item)
    assert not ok and REASON in text and "not ready for review" in text


def test_a_guard_reason_refuses_any_other_agent_update_too(manager):
    seams.register_write_guard(PLUGIN, FakeGuard())
    store, item = _item(manager)
    with pytest.raises(TaskManagerInvalid, match=f"refused: {REASON}"):
        store.update(item, actor="claude", review_fields={"review_summary": "after"})
    assert not store.item(item).get("review_summary")


def test_the_guard_is_asked_what_the_write_says(manager):
    guard = FakeGuard(reason=None)
    seams.register_write_guard(PLUGIN, guard)
    store, item = _item(manager, "the item words")
    store.update(item, actor="claude", state="review", review_fields={"review_summary": "summary words", "review_description": "description words"})
    write = guard.asked[-1]
    assert (write.op, write.item_id, write.state_before, write.state_after) == (seams.UPDATE, item, "open", "review")
    assert "the item words" in write.texts and "summary words" in write.texts and set(write.written) == {"summary words", "description words"}


def test_the_owner_is_never_asked_and_never_refused(manager):
    guard = FakeGuard()
    seams.register_write_guard(PLUGIN, guard)
    store, item = _item(manager)
    assert store.update(item, actor="joe", state="review", review_fields=REVIEW_TEXT)["state"] == "review"
    assert guard.asked == []


def test_a_reply_is_never_refused_and_a_reason_withdraws_review(manager):
    store, item = _in_review(manager)
    seams.register_write_guard(PLUGIN, FakeGuard())
    _reply(manager, item, text="a note")
    assert "a note" in [m["text"] for m in store.item(item)["thread"]] and store.item(item)["state"] == "open"
    with closing(store._connect(False)) as conn:
        assert state_log.newest(conn, item)["detail"] == f"{owner_guards.WITHDRAWN}: {REASON}"


def test_a_reply_on_an_item_not_in_review_never_asks_the_guard(manager):
    guard = FakeGuard()
    seams.register_write_guard(PLUGIN, guard)
    store, item = _item(manager)
    _reply(manager, item, text="a note")
    assert guard.asked == [] and store.item(item)["state"] == "open"


def test_a_fork_is_asked_on_its_own(manager):
    seams.register_write_guard(PLUGIN, FakeGuard())
    _, item = _item(manager)
    ok, text = call(manager, "task_manager_fork", {"item": item, "fork_state": "review"})
    assert not ok and REASON in text


@pytest.mark.parametrize("error", [ValueError("bad"), OSError("disk"), LookupError("none"), TypeError("type"), RuntimeError("boom")])
def test_a_guard_that_raises_is_logged_and_skipped(manager, error):
    guard = FakeGuard(raises=error)
    seams.register_write_guard(PLUGIN, guard)
    _, item = _item(manager)
    with structlog.testing.capture_logs() as logs:
        assert _review(manager, item)[0]
    failed = [e for e in logs if e["event"] == "task_manager_write_guard_failed"]
    assert guard.asked and failed and failed[0]["plugin"] == PLUGIN and failed[0]["error"] == type(error).__name__


def test_one_failing_guard_does_not_hide_another_guards_reason(manager):
    seams.register_write_guard("aaa-broken", FakeGuard(raises=ValueError("x")))
    seams.register_write_guard(PLUGIN, FakeGuard())
    try:
        _, item = _item(manager)
        ok, text = _review(manager, item)
        assert not ok and REASON in text
    finally:
        seams.unregister_write_guard("aaa-broken")




def _section(core: bool = False, rev: int = 3) -> seams.GuideSection:
    return seams.GuideSection(PLUGIN, "fakekey", "A fake rule", "Say the magic word before you write.", rev, core=core)


def test_with_no_section_registered_the_guide_is_the_bundled_one_and_names_no_sections(manager):
    assert guide_rev.guide_section_revs() == {}
    assert "fakekey" not in guide_rev.guide_answer()["guide"]
    ok, out = call(manager, "task_manager_guide", {}, raw=True)
    assert ok and "guide_sections" not in out


def test_a_section_is_found_by_its_key_listed_in_the_index_and_in_detail(manager):
    seams.register_guide_section(_section())
    answer = guide_rev.guide_answer()["guide"]
    assert "fakekey A fake rule" in answer and "Say the magic word" not in answer
    one = guide_rev.guide_answer(topic="fakekey")
    assert one["topic"] == "fakekey" and "Say the magic word" in one["guide"] and "section rev 3" in one["guide"]
    assert "Say the magic word" in guide_rev.guide_answer(detail=True)["guide"]
    assert guide_rev.guide_answer(topic=31)["topic"].startswith("31.")
    assert guide_rev.guide_section_revs() == {"guide_sections": {PLUGIN: 3}}
    ok, out = call(manager, "task_manager_guide", {}, raw=True)
    assert ok and out["guide_sections"] == {PLUGIN: 3}


def test_a_core_section_is_in_the_default_answer(manager):
    seams.register_guide_section(_section(core=True))
    assert "Say the magic word" in guide_rev.guide_answer()["guide"]


def test_a_withdrawn_section_is_gone_again(manager):
    seams.register_guide_section(_section())
    seams.unregister_guide_section(PLUGIN)
    assert guide_rev.guide_section_revs() == {} and "fakekey" not in guide_rev.guide_answer()["guide"]
    with pytest.raises(Exception, match="fakekey"):
        guide_rev.guide_answer(topic="fakekey")
