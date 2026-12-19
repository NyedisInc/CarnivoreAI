
from __future__ import annotations

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.attention import ask_mirror
from src.core.attention.side_effects import AttentionSideEffects
from src.core.swarm import switch
from src.core.work.storage import WorkStorage
from src.plugins.sdk import ask_events
from src.plugins.taskmanager import rules, terminal_mirror
from src.plugins.taskmanager.cards import policy
from src.plugins.taskmanager.store import TaskManagerStore

KEY = "session-key-1"


@pytest.fixture()
def store(tmp_path: Path) -> TaskManagerStore:
    policy.drain_kicks()
    return TaskManagerStore(WorkStorage(tmp_path / "work"), notify=lambda key: None)


@pytest.fixture()
def events():
    ask_events.reset()
    seen = []
    ask_events.subscribe(seen.append)
    yield seen
    ask_events.reset()


def _toast():
    return SimpleNamespace(title="swarm: claude has a question", body=None, detail=SimpleNamespace(snippet="which database?"))


def test_the_card_is_one_per_open_ask_and_closes_as_carnivores_move(store):
    first = terminal_mirror.post_card(store, "7", KEY, "which database?")
    assert first is not None and terminal_mirror.post_card(store, "7", KEY, "which database?") is None
    item = store.item(first)
    assert item["kind"] == rules.QUESTION and item["created_by"] == rules.CLAUDE and item["status"] == "question"
    assert terminal_mirror.close_cards(store, KEY) == [first]
    closed = store.item(first)
    assert closed["state"] == rules.DONE and closed["status"] != "question"
    assert not any(m["kind"] == "question" and not m["answered"] for m in closed["thread"])
    assert terminal_mirror.close_cards(store, KEY) == []
    assert terminal_mirror.post_card(store, "7", KEY, "the next ask") not in (None, first)


def test_close_is_never_the_owners_tick(store):
    item = terminal_mirror.post_card(store, "7", KEY, "ok?")
    terminal_mirror.close_cards(store, KEY)
    with closing(store._read_connection()) as conn:
        moves = conn.execute("SELECT by, detail FROM work_card_events WHERE item_id = ? AND kind = 'state' AND to_col = 'done'", (item,)).fetchall()
    assert [tuple(m) for m in moves] == [("carnivore", terminal_mirror.CLOSE_DETAIL)]


def test_the_host_publishes_only_a_mirrored_reason_while_the_swarm_is_on(events, monkeypatch):
    monkeypatch.setattr(switch, "is_on", lambda: True)
    ask_mirror.opened("ses_1", "cloude_a@1", "question", _toast())
    ask_mirror.opened("ses_1", "cloude_a@1", "input", _toast())
    assert [(e.opened, e.reason, e.text) for e in events] == [(True, "question", "swarm: claude has a question: which database?")]
    monkeypatch.setattr(switch, "is_on", lambda: False)
    ask_mirror.opened("ses_1", "cloude_a@1", "permission", _toast())
    assert len(events) == 1
    ask_mirror.closed("ses_1", "cloude_a@1")
    assert events[-1].opened is False


def test_the_watchers_held_ask_and_its_answer_reach_the_mirror(events, monkeypatch):
    monkeypatch.setattr(switch, "is_on", lambda: True)
    effects = AttentionSideEffects(SimpleNamespace(_toast_inbox=SimpleNamespace(ack=lambda *a: False)))
    target = SimpleNamespace(session_id="ses_1", key="cloude_a@1")
    asking = SimpleNamespace(state="needs_user", reason="question")
    effects.hold_ask(target, asking, SimpleNamespace(session_id="ses_1", id="t1", title="t", body=None, detail=None))
    effects.withdraw_answered_ask(target, SimpleNamespace(state="busy", reason="streaming"))
    assert [e.opened for e in events] == [True, False] and events[0].key == "cloude_a@1"


def test_a_typed_reply_names_one_option_or_nothing():
    assert ask_mirror._pick(("Blue", "Red"), "2") == "Red"
    assert ask_mirror._pick(("Blue", "Red"), " blue ") == "Blue"
    assert ask_mirror._pick(("Blue", "Red"), "3") is None and ask_mirror._pick(("Blue", "Red"), "maybe red") is None


@pytest.mark.asyncio
async def test_the_answer_door_refuses_a_permission_and_a_multi_question_ask():
    def door(dialog):
        observation = SimpleNamespace(evidence=SimpleNamespace(dialog=dialog))
        state = SimpleNamespace(session_manager=SimpleNamespace(get_session_info=lambda sid: _async(SimpleNamespace())),
                                attention_watcher=SimpleNamespace(observation_for=lambda sid: observation))
        return ask_mirror.answerer(state)

    base = dict(startup_kind=None, multi_select=False, tabs=(), options=("Yes", "No"), fingerprint="f" * 64)
    assert await door(SimpleNamespace(kind="permission", **base))("ses_1", "yes") is False
    assert await door(SimpleNamespace(kind="ask_user_question", **{**base, "tabs": (1, 2)}))("ses_1", "yes") is False
    assert await door(SimpleNamespace(kind="ask_user_question", **{**base, "startup_kind": "trust"}))("ses_1", "yes") is False
    assert await door(None)("ses_1", "yes") is False


async def _async(value):
    return value
