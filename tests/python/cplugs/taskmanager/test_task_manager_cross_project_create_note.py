
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from src.core.mcp import session_creators
from src.core.mcp.caller import AgentCaller
from src.plugins.host import runtime
from src.plugins.sdk import ports
from src.plugins.sdk.project_lists import NAME
from src.plugins.taskmanager import project_port
from src.plugins.taskmanager.rules import JOE
from tests.python.cplugs.taskmanager.test_task_manager_routes import app  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_tags import store_of


def _thread(store, item_id: int) -> list:
    return store.item(item_id)["thread"]


def test_the_note_goes_on_the_item_the_caller_is_working(app):
    store = store_of(app)
    claimed = store.add("12", "fix the api", actor=JOE)
    store.mark_working(claimed["id"], "uuid-caller")
    port = project_port.ProjectListsPort(runtime.host_for(app).context("taskmanager", background=True))

    assert port.note_cross_project_create("uuid-caller", "Fleet", "fleet api fix") == claimed["id"]

    [note] = [m for m in _thread(store, claimed["id"]) if m["kind"] == "info" and "another project" in m["text"]]
    assert "Fleet" in note["text"] and "fleet api fix" in note["text"]


def test_a_caller_with_no_claimed_item_writes_nothing(app):
    store = store_of(app)
    idle = store.add("12", "not claimed", actor=JOE)
    port = project_port.ProjectListsPort(runtime.host_for(app).context("taskmanager", background=True))
    assert port.note_cross_project_create("uuid-caller", "Fleet", "x") is None
    assert [m for m in _thread(store, idle["id"]) if "another project" in m["text"]] == []


class Spy:

    def __init__(self) -> None:
        self.notes = []

    def note_cross_project_create(self, caller_key, project_name, label):
        self.notes.append((caller_key, project_name, label))
        return 1


def _info(session_id: str, tmux: str, project: int, name: str, uuid: str, label: str = "") -> SimpleNamespace:
    return SimpleNamespace(session=SimpleNamespace(id=session_id), tmux_session=tmux, host_key="local", project_id=project,
                           project_name=name, session_uuid=uuid, label=label)


def _manager(*infos):
    async def listing():
        return list(infos)

    return SimpleNamespace(list_session_infos=listing)


def _note(manager, created_id: str, caller: AgentCaller) -> list:
    spy = Spy()
    ports.register(NAME, spy)
    try:
        asyncio.run(session_creators.note_cross_project(manager, created_id, caller))
    finally:
        ports.unregister(NAME)
    return spy.notes


CALLER = AgentCaller("ses_a", "carnivore_a", "ses_a")


def test_a_session_in_another_project_is_noted_with_the_project_and_the_new_session():
    manager = _manager(_info("ses_a", "carnivore_a", 1, "Home", "uuid-a"), _info("ses_b", "carnivore_b", 2, "Fleet", "uuid-b", "fleet api fix"))
    assert _note(manager, "ses_b", CALLER) == [("uuid-a", "Fleet", "fleet api fix")]


def test_a_session_in_the_callers_own_project_is_not_noted():
    manager = _manager(_info("ses_a", "carnivore_a", 1, "Home", "uuid-a"), _info("ses_b", "carnivore_b", 1, "Home", "uuid-b"))
    assert _note(manager, "ses_b", CALLER) == []


def test_an_owner_token_is_not_an_agent_and_is_not_noted():
    token = AgentCaller("mcp-token:1", "mcp-token:1", "mcp-token:1", token_name="phone")
    manager = _manager(_info("ses_a", "carnivore_a", 1, "Home", "uuid-a"), _info("ses_b", "carnivore_b", 2, "Fleet", "uuid-b"))
    assert _note(manager, "ses_b", token) == []
