
from __future__ import annotations

import json

import pytest

from src.plugins.taskmanager import service, structured
from src.plugins.taskmanager.answer_writer import AnswerWriter
from tests.python.cplugs.taskmanager.test_task_manager_mcp import call, huddle_store, manager  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_routes import app, client  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_schedule import env  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_waits import ROUTE, park, told  # noqa: F401

MAPPING = {"cleared": "ran", "failed": "failed", "skipped": "skip"}


def pills(**extra) -> dict:
    return {"id": "run", "type": "single", "prompt": "did the script run?",
            "options": [{"id": "ran", "label": "ran"}, {"id": "failed", "label": "failed"}, {"id": "skip", "label": "skip"}], **extra}


def ask_on(env, item: int, question: dict) -> int:
    text, parts = structured.build(None, "queued script", [question])
    return env.store.post(item, text, actor="claude", kind="question", parts=parts)["message"]["id"]


def parked_with_ask(client, env, question: dict):  # noqa: F811
    item = env.add(client)["id"]
    token = park(env.store, item)["wait_token"]
    return item, token, ask_on(env, item, question)


def thread(env, item: int) -> list:
    return env.store.item(item)["thread"]


@pytest.mark.parametrize("result,option", [("cleared", "ran"), ("failed", "failed"), ("skipped", "skip")])
def test_the_callback_answers_the_card_with_the_mapped_option_as_a_callback(client, env, told, result, option):  # noqa: F811
    item, token, message = parked_with_ask(client, env, pills(wait_answers=MAPPING))
    done = client.post(ROUTE.format(item), json={"token": token, "result": result})
    assert done.status_code == 200
    asked = next(m for m in thread(env, item) if m["id"] == message)
    answer = next(m for m in thread(env, item) if m.get("answers_to") == message)
    assert asked["answered"] is True
    assert answer["answers"]["run"]["choice"] == option and answer["source"] == "callback"
    assert answer["author"] != "joe" and answer["author_key"] == "carnivore"
    assert answer["unread"] is False


def test_the_owner_answering_first_wins_and_the_callback_only_clears_the_wait(client, env, told):  # noqa: F811
    item, token, message = parked_with_ask(client, env, pills(wait_answers=MAPPING))
    AnswerWriter(env.store).submit(message, {"run": {"choice": "skip"}})
    done = client.post(ROUTE.format(item), json={"token": token, "result": "cleared"})
    assert done.status_code == 200 and env.store.item(item)["state"] == "open"
    answers = [m for m in thread(env, item) if m.get("answers_to") == message]
    assert len(answers) == 1 and answers[0]["answers"]["run"]["choice"] == "skip" and "source" not in answers[0]


def test_a_callback_with_no_mapping_leaves_the_card_open_as_before(client, env, told):  # noqa: F811
    item, token, message = parked_with_ask(client, env, pills())
    assert client.post(ROUTE.format(item), json={"token": token, "result": "cleared"}).status_code == 200
    assert next(m for m in thread(env, item) if m["id"] == message)["answered"] is False
    assert not [m for m in thread(env, item) if m.get("answers_to")]


def test_a_result_the_mapping_leaves_out_does_not_answer(client, env, told):  # noqa: F811
    item, token, message = parked_with_ask(client, env, pills(wait_answers={"cleared": "ran"}))
    assert client.post(ROUTE.format(item), json={"token": token, "result": "failed"}).status_code == 200
    assert next(m for m in thread(env, item) if m["id"] == message)["answered"] is False


@pytest.mark.parametrize("question,why", [
    (pills(wait_answers={"maybe": "ran"}), "maybe"),
    (pills(wait_answers={"cleared": "nope"}), "nope"),
    (pills(wait_answers=["ran"]), "object"),
    ({"id": "yn", "type": "yes_no", "prompt": "ok?", "wait_answers": {"cleared": "ran"}}, "single"),
])
def test_a_bad_mapping_is_refused_when_the_ask_is_made(manager, monkeypatch, question, why):  # noqa: F811
    monkeypatch.setattr(service, "surface_question", lambda ctx, sid, item, message: True)
    item = huddle_store(manager).add("all", "x", actor="joe")["id"]
    ok, text = call(manager, "task_manager_ask", {"item": item, "questions": [question]})
    assert not ok and why in text and "wait_answers" in text


def test_a_mapped_question_must_be_alone_in_its_ask(manager, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service, "surface_question", lambda ctx, sid, item, message: True)
    item = huddle_store(manager).add("all", "x", actor="joe")["id"]
    ok, text = call(manager, "task_manager_ask", {"item": item, "questions": [pills(wait_answers=MAPPING), "anything else?"]})
    assert not ok and "wait_answers" in text and "only question" in text


def test_a_good_mapping_is_stored_on_the_question_and_the_tool_schema_offers_it(manager, monkeypatch):  # noqa: F811
    from src.core.mcp import tools

    monkeypatch.setattr(service, "surface_question", lambda ctx, sid, item, message: True)
    store = huddle_store(manager)
    item = store.add("all", "x", actor="joe")["id"]
    ok, asked = call(manager, "task_manager_ask", {"item": item, "questions": [pills(wait_answers=MAPPING)]})
    assert ok, asked
    assert store.item(item)["thread"][0]["form"][0]["wait_answers"] == MAPPING
    spec = next(d for d in tools.tool_definitions() if d["name"] == "task_manager_ask")["inputSchema"]["properties"]["questions"]
    assert "wait_answers" in json.dumps(spec)
