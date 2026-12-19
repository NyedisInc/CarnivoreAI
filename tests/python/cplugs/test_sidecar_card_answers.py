
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth import require_auth
from src.plugins.host import sidecar_task_manager_routes as routes_mod
from src.plugins.host.peer_refusal import refuse_peer_token_writes
from src.plugins.host.sidecar_task_manager import SidecarTaskManager
from src.plugins.host.sidecar_task_manager_decl import COMMAND_ACTION_SLOT, CommandActionDecl, TaskManagerDecl
from src.plugins.host.sidecar_tm_answers import SidecarQuestionAnswers
from src.plugins.runtime import guards
from src.plugins.runtime.dispatch import HostDispatcher, HostServices, PluginContext
from src.plugins.runtime.owner_tokens import OwnerTokens
from src.plugins.sdk import task_manager_seams as seams

PLUGIN = "handoffs"
PATTERN = "~/.handoff/handoff "
LINE = "ssh -t mini '~/.handoff/handoff 20261125-x'"


class FakeAnswerer:

    def __init__(self, refuse: str = "") -> None:
        self.refuse, self.answered = refuse, []  # type: str, List[Dict[str, Any]]

    async def open_questions(self, claims: seams.Claims) -> List[Dict[str, Any]]:
        cards = [{"item_id": 7, "question_id": 41, "command": LINE, "options": ["ran", "failed"]},
                 {"item_id": 8, "question_id": 42, "command": "make deploy", "options": ["ran"]}]
        return [c for c in cards if claims(c["command"])]

    async def answer(self, item_id: int, question_id: int, option: str, plugin_id: str, claims: seams.Claims) -> Dict[str, Any]:
        if self.refuse:
            raise seams.CardAnswerRefused(self.refuse, "refused")
        assert claims(LINE) and not claims("make deploy")
        self.answered.append({"item_id": item_id, "question_id": question_id, "option": option, "plugin": plugin_id})
        return {"message_id": 99}


def _hooks(contains: tuple = (PATTERN,)) -> SidecarTaskManager:
    hooks = SidecarTaskManager(lambda pid: None, None, lambda: None)
    decl = TaskManagerDecl(command_actions=(CommandActionDecl(id="run", label="run", contains=contains, starts_with=("x ",)),))
    d = SimpleNamespace(id=PLUGIN, manifest=SimpleNamespace(task_manager=decl, name="handoffs", tier="local"))
    hooks.started(d, frozenset({"taskmanager.hooks"}), frozenset({COMMAND_ACTION_SLOT}))
    return hooks


def _ctx(granted: tuple = ("taskmanager.hooks",)) -> PluginContext:
    return PluginContext(plugin_id=PLUGIN, install_key="uuid-1", data_dir=Path("/nonexistent"), granted=frozenset(granted), tier="local")


def _call(answers: SidecarQuestionAnswers, method: str, params: Dict[str, Any], ctx: Optional[PluginContext] = None) -> Any:
    dispatcher = HostDispatcher(HostServices(activity=lambda row: None, card_answers=answers.call), OwnerTokens())
    return asyncio.run(dispatcher.handle(ctx or _ctx(), method, params))


def test_the_methods_need_the_hooks_grant():
    answers = SidecarQuestionAnswers(_hooks().contains_of, lambda: FakeAnswerer())
    with pytest.raises(guards.Refused) as refused:
        _call(answers, "taskmanager.questions", {}, _ctx(granted=()))
    assert refused.value.code == "not_granted"


def test_the_listing_uses_only_the_plugins_own_contains_patterns():
    answers = SidecarQuestionAnswers(_hooks().contains_of, lambda: FakeAnswerer())
    assert _call(answers, "taskmanager.questions", {}) == {"questions": [{"item_id": 7, "question_id": 41, "command": LINE,
                                                                          "options": ["ran", "failed"]}]}


def test_an_answer_reaches_the_task_manager_as_the_plugin():
    fake = FakeAnswerer()
    answers = SidecarQuestionAnswers(_hooks().contains_of, lambda: fake)
    done = _call(answers, "taskmanager.answer", {"item_id": 7, "question_id": 41, "option": "ran"})
    assert done == {"answered": True, "item_id": 7, "question_id": 41, "option": "ran", "message_id": 99}
    assert fake.answered == [{"item_id": 7, "question_id": 41, "option": "ran", "plugin": PLUGIN}]


@pytest.mark.parametrize("contains", [(), None])
def test_no_live_contains_patterns_is_not_claimed(contains):
    patterns_of = _hooks(contains).contains_of if contains is not None else (lambda pid: None)
    answers = SidecarQuestionAnswers(patterns_of, lambda: FakeAnswerer())
    with pytest.raises(guards.Refused) as refused:
        _call(answers, "taskmanager.answer", {"item_id": 7, "question_id": 41, "option": "ran"})
    assert refused.value.code == "not_claimed"


def test_the_task_manager_off_is_unavailable():
    answers = SidecarQuestionAnswers(_hooks().contains_of, lambda: None)
    with pytest.raises(guards.Refused) as refused:
        _call(answers, "taskmanager.questions", {})
    assert refused.value.code == "unavailable"


@pytest.mark.parametrize("reason,code", [(seams.ALREADY_ANSWERED, "already_answered"), (seams.NOT_FOUND, "not_found"),
                                         (seams.INVALID, "invalid_params"), (seams.NOT_CLAIMED, "not_claimed")])
def test_a_task_manager_refusal_keeps_its_reason(reason, code):
    answers = SidecarQuestionAnswers(_hooks().contains_of, lambda: FakeAnswerer(refuse=reason))
    with pytest.raises(guards.Refused) as refused:
        _call(answers, "taskmanager.answer", {"item_id": 7, "question_id": 41, "option": "ran"})
    assert refused.value.code == code


@pytest.mark.parametrize("params", [{"item_id": "7", "question_id": 41, "option": "ran"}, {"item_id": 7, "question_id": 0, "option": "ran"},
                                    {"item_id": 7, "question_id": 41, "option": ""}, {"item_id": True, "question_id": 41, "option": "ran"}])
def test_bad_params_are_refused(params):
    answers = SidecarQuestionAnswers(_hooks().contains_of, lambda: FakeAnswerer())
    with pytest.raises(guards.Refused) as refused:
        _call(answers, "taskmanager.answer", params)
    assert refused.value.code == "invalid_params"


@pytest.fixture
def owner(monkeypatch):
    state = {"fake": FakeAnswerer()}
    live = SimpleNamespace(card_answers=SidecarQuestionAnswers(_hooks().contains_of, lambda: state["fake"]))
    app = FastAPI()
    app.include_router(routes_mod.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: None
    app.dependency_overrides[refuse_peer_token_writes] = lambda: None
    monkeypatch.setattr(routes_mod.runtime, "host_for", lambda app_: SimpleNamespace(sidecar_runtime=lambda: live))
    return TestClient(app), state


def test_the_owner_routes_list_and_answer_the_same(owner):
    client, state = owner
    listed = client.get("/api/v1/cplug-owner/command-questions", params={"cplug_id": PLUGIN})
    assert listed.status_code == 200 and [q["question_id"] for q in listed.json()["questions"]] == [41]
    done = client.post("/api/v1/cplug-owner/command-answer", json={"cplug_id": PLUGIN, "item_id": 7, "question_id": 41, "option": "failed"})
    assert done.status_code == 200 and done.json()["message_id"] == 99 and state["fake"].answered[0]["option"] == "failed"


@pytest.mark.parametrize("reason,status", [(seams.ALREADY_ANSWERED, 409), (seams.NOT_FOUND, 404), (seams.NOT_CLAIMED, 403), (seams.INVALID, 400)])
def test_the_answer_route_maps_refusals(owner, reason, status):
    client, state = owner
    state["fake"] = FakeAnswerer(refuse=reason)
    done = client.post("/api/v1/cplug-owner/command-answer", json={"cplug_id": PLUGIN, "item_id": 7, "question_id": 41, "option": "ran"})
    assert done.status_code == status


def test_another_plugin_with_no_live_actions_is_refused_on_the_route(owner):
    client, _ = owner
    assert client.get("/api/v1/cplug-owner/command-questions", params={"cplug_id": "other"}).status_code == 403
