
from __future__ import annotations

import asyncio

import pytest

from src.plugins.sdk import task_manager_seams as seams
from src.plugins.taskmanager import card_answer_port, plugin_answers, structured
from src.plugins.taskmanager.answer_writer import AnswerWriter
from src.plugins.taskmanager.rules import TaskManagerAnswered, TaskManagerInvalid, TaskManagerNotFound
from tests.python.cplugs.taskmanager.test_task_manager_routes import app, client  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_schedule import env  # noqa: F401

PATTERN = "~/.handoff/handoff "
LINE = "ssh -t mac-mini-m4 '~/.handoff/handoff 20261125-fleet'"
CLAIMS = seams.contains_matcher([PATTERN])


def card(command: str = LINE) -> dict:
    return {"id": "run", "type": "single", "prompt": "did it run?", "command": {"text": command, "lang": "bash"},
            "options": [{"id": "ran", "label": "ran it"}, {"id": "failed", "label": "failed"}]}


def ask_on(env, question: dict) -> tuple:  # noqa: F811
    item = env.store.add("all", "queued script", actor="joe")["id"]
    text, parts = structured.build(None, "queued script", [question])
    return item, env.store.post(item, text, actor="claude", kind="question", parts=parts)["message"]["id"]


def thread(env, item: int) -> list:  # noqa: F811
    return env.store.item(item)["thread"]


def test_a_plugin_answers_the_card_it_claims_as_itself(env):  # noqa: F811
    item, message = ask_on(env, card())
    AnswerWriter(env.store).answer_by_plugin(item, message, "ran", "handoffs", CLAIMS)
    asked = next(m for m in thread(env, item) if m["id"] == message)
    answer = next(m for m in thread(env, item) if m.get("answers_to") == message)
    assert asked["answered"] is True
    assert answer["answers"]["run"]["choice"] == "ran" and answer["source"] == "plugin:handoffs"
    assert answer["author"] != "joe" and answer["author_key"] == "carnivore" and answer["unread"] is False


@pytest.mark.parametrize("question", [card("~/.other/tool x"), {"id": "pick", "type": "single", "prompt": "which?",
                                                                 "options": [{"id": "ran", "label": "a"}, {"id": "b", "label": "b"}]}])
def test_a_card_whose_command_the_plugin_does_not_claim_is_refused(env, question):  # noqa: F811
    item, message = ask_on(env, question)
    with pytest.raises(plugin_answers.TaskManagerNotClaimed):
        AnswerWriter(env.store).answer_by_plugin(item, message, "ran", "handoffs", CLAIMS)
    assert next(m for m in thread(env, item) if m["id"] == message)["answered"] is False


def test_an_option_the_card_lacks_is_refused(env):  # noqa: F811
    item, message = ask_on(env, card())
    with pytest.raises(TaskManagerInvalid) as refused:
        AnswerWriter(env.store).answer_by_plugin(item, message, "skip", "handoffs", CLAIMS)
    assert "skip" in str(refused.value) and next(m for m in thread(env, item) if m["id"] == message)["answered"] is False


def test_the_owner_answering_first_wins_and_the_card_is_never_changed(env):  # noqa: F811
    item, message = ask_on(env, card())
    AnswerWriter(env.store).submit(message, {"run": {"choice": "failed"}})
    with pytest.raises(TaskManagerAnswered):
        AnswerWriter(env.store).answer_by_plugin(item, message, "ran", "handoffs", CLAIMS)
    answers = [m for m in thread(env, item) if m.get("answers_to") == message]
    assert len(answers) == 1 and answers[0]["answers"]["run"]["choice"] == "failed" and "source" not in answers[0]


def test_a_question_not_on_that_item_is_not_found(env):  # noqa: F811
    item, message = ask_on(env, card())
    other = env.store.add("all", "another", actor="joe")["id"]
    with pytest.raises(TaskManagerNotFound):
        AnswerWriter(env.store).answer_by_plugin(other, message, "ran", "handoffs", CLAIMS)
    with pytest.raises(TaskManagerNotFound):
        AnswerWriter(env.store).answer_by_plugin(item, message + 999, "ran", "handoffs", CLAIMS)


def test_the_listing_names_only_open_cards_the_plugin_claims(env):  # noqa: F811
    mine, mine_q = ask_on(env, card())
    _, other_q = ask_on(env, card("~/.other/tool x"))
    done, done_q = ask_on(env, card())
    AnswerWriter(env.store).submit(done_q, {"run": {"choice": "ran"}})
    listed = AnswerWriter(env.store).open_command_questions(CLAIMS)
    assert listed == [{"item_id": mine, "question_id": mine_q, "command": LINE, "options": ["ran", "failed"]}]
    assert other_q not in [q["question_id"] for q in listed]


def test_the_port_maps_refusals_to_seam_reasons_and_answers(env):  # noqa: F811
    port = card_answer_port.CardAnswerPort(env.ctx)
    item, message = ask_on(env, card())
    with pytest.raises(seams.CardAnswerRefused) as refused:
        asyncio.run(port.answer(item, message, "nope", "handoffs", CLAIMS))
    assert refused.value.reason == seams.INVALID
    assert asyncio.run(port.open_questions(CLAIMS))[0]["question_id"] == message
    done = asyncio.run(port.answer(item, message, "failed", "handoffs", CLAIMS))
    assert done["message_id"] == next(m for m in thread(env, item) if m.get("answers_to") == message)["id"]
    with pytest.raises(seams.CardAnswerRefused) as again:
        asyncio.run(port.answer(item, message, "ran", "handoffs", CLAIMS))
    assert again.value.reason == seams.ALREADY_ANSWERED


def test_a_plugin_answer_leaves_the_list_untold_like_an_owner_answer(env):  # noqa: F811
    item, message = ask_on(env, card())
    key = env.store.item(item)["list"]
    env.store.summary()
    with env.store._immediate() as conn:
        from src.plugins.taskmanager import sends
        sends.record_send(conn, [key], env.store._next_seq(conn))
    assert not env.store.summary()["lists"][key].get("untold")
    AnswerWriter(env.store).answer_by_plugin(item, message, "ran", "handoffs", CLAIMS)
    assert env.store.summary()["lists"][key]["untold"] is True


def test_the_port_queues_the_tell_for_the_asking_session_after_a_plugin_answer(env):  # noqa: F811
    from src.plugins.taskmanager import send_queue
    port = card_answer_port.CardAnswerPort(env.ctx)
    item, message = ask_on(env, card())
    key = env.store.item(item)["list"]
    send_queue._queue.drop(key)
    asyncio.run(port.answer(item, message, "ran", "handoffs", CLAIMS))
    assert send_queue.is_queued(key)


def test_a_replaced_command_card_is_refused_with_reason_replaced(env):  # noqa: F811
    item, message = ask_on(env, card())
    text, parts = structured.build(None, "newer", [card()])
    env.store.post(item, text, actor="claude", kind="question", parts=parts)
    with pytest.raises(TaskManagerAnswered) as refused:
        AnswerWriter(env.store).answer_by_plugin(item, message, "ran", "handoffs", CLAIMS)
    assert refused.value.reason == "replaced"
    other_item, other = ask_on(env, card())
    AnswerWriter(env.store).submit(other, {"run": {"choice": "failed"}})
    with pytest.raises(TaskManagerAnswered) as answered:
        AnswerWriter(env.store).answer_by_plugin(other_item, other, "ran", "handoffs", CLAIMS)
    assert answered.value.reason == "answered"
