
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.core.sessions import ghost_mode
from tests.python.pack.session_place.test_session_place_mcp import B, create, make_view, payload, world  # noqa: F401
from tests.python.sessions.test_quiet_helpers import ALL_ABSENT, HELPERS, OFF, _state, writes  # noqa: F401

BY_MODE = [pytest.param(OFF, [], id="off"), pytest.param(ALL_ABSENT, [(True, True)], id="all"), pytest.param(HELPERS, [(False, True)], id="helpers")]


def _info(session_id: str, row: int, name: str, epoch: int) -> SimpleNamespace:
    return SimpleNamespace(session=SimpleNamespace(id=session_id, tmux_created_epoch=epoch),
                           session_row_id=row, tmux_session=name, startup_gate="ready")


@pytest.mark.asyncio
@pytest.mark.parametrize("values,expected", BY_MODE)
async def test_agent_spawn_stamps_its_child(monkeypatch, tmp_path, writes, values, expected):  # noqa: F811
    from src.api import session_crud_routes
    from src.core import session_change_notice
    from src.core.crosstalk import bus, directory, spawn, spawn_layout, store
    from src.core.flow_data import spawn_links
    from src.core.mcp import beast_mode, write_tools
    from src.core.mcp.caller import AgentCaller

    parent, child = _info("ses_parent", 7, "cloude_parent", 101), _info("ses_child", 8, "cloude_child", 102)
    listed = [parent]

    class View:

        app = SimpleNamespace(state=_state(values))

        def fresh(self):
            return self

        async def list_session_infos(self):
            return list(listed)

        async def live_ids_now(self):
            return {one.session.id for one in listed}

    view = View()
    view.app.state.session_manager = view

    async def create(_request, request, **_kwargs):
        listed.append(child)
        return SimpleNamespace(id="ses_child", working_dir=str(tmp_path))

    async def cards(_view, **_kwargs):
        return [{"id": "ses_parent", "session_uuid": "uuid-parent", "name": "parent"},
                {"id": "ses_child", "session_uuid": "uuid-child", "name": "child"}]

    async def send(_view, _caller, **_kwargs):
        return {"id": "m-1", "thread": "t-1", "status": "queued"}

    async def park(_view, _caller, *args):
        return await args[-1](True)

    async def persist(_app, _parent, _child):
        return "saved"

    monkeypatch.setattr(session_crud_routes, "create_session_with_extra", create)
    monkeypatch.setattr(directory, "list_cards", cards)
    monkeypatch.setattr(store, "grant_contact", lambda *a, **k: None)
    monkeypatch.setattr(bus, "send", send)
    monkeypatch.setattr(write_tools, "park", park)
    monkeypatch.setattr(spawn_layout, "persist", persist)
    monkeypatch.setattr(session_change_notice, "publish", lambda *_a: 1)
    monkeypatch.setattr(beast_mode, "approval_skip", lambda _action: False)
    monkeypatch.setattr(spawn_links, "record_quietly", lambda **_kw: None)
    write_tools._created.clear()
    try:
        body = spawn.SpawnRequest(provider="codex", task="fix the failing test", working_dir=str(tmp_path), report_back=True)
        await spawn.spawn(view, AgentCaller("ses_parent", "cloude_parent", "ses_parent"), body)
    finally:
        write_tools._created.clear()
    assert writes == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("values,expected", BY_MODE)
async def test_swarm_spawn_stamps_its_body(monkeypatch, writes, values, expected):  # noqa: F811
    from src.core.swarm import body_create, launch, profiles, store as swarm_store

    async def create_session(**_kwargs):
        return SimpleNamespace(id="ses_body")

    async def get_session_info(_id):
        return SimpleNamespace(session_row_id=5, tmux_session="cloude_body", session=SimpleNamespace(tmux_created_epoch=9))

    manager = SimpleNamespace(create_session=create_session, get_session_info=get_session_info)
    monkeypatch.setattr(body_create, "_prepare", lambda _dir, _agent: {"display_name": "proj"})
    monkeypatch.setattr(launch, "swarm_argv", lambda _agent, _dir: [])
    monkeypatch.setattr(profiles, "effective_profile", lambda _agent: None)
    monkeypatch.setattr(swarm_store, "set_session_row", lambda *_a, **_k: None)
    monkeypatch.setattr(body_create.db, "connect", lambda *_a, **_k: SimpleNamespace(
        execute=lambda *_q: SimpleNamespace(fetchone=lambda: ("uuid-body",)), close=lambda: None))
    app_state = SimpleNamespace(session_manager=manager, **vars(_state(values)))
    agent = {"id": 1, "repo_dir": "/tmp/body", "harness": "claude", "model": None, "display_name": "body"}
    identity = await body_create.create_body(app_state, agent)
    assert identity.session_id == "ses_body" and writes == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("values,expected", BY_MODE)
async def test_delegate_and_pack_jobs_stamp_their_worker(monkeypatch, writes, values, expected):  # noqa: F811
    from src.api import session_crud_routes
    from src.core.pack.jobs import agent_launch

    async def create(_request, _body, **_kwargs):
        return SimpleNamespace(id="ses_worker")

    async def get_session_info(session_id=None):
        return SimpleNamespace(tmux_session="cloude_w", session_row_id=3, session=SimpleNamespace(tmux_created_epoch=4))

    monkeypatch.setattr(session_crud_routes, "create_session_with_extra", create)
    monkeypatch.setattr(agent_launch, "_uuid_of_row", lambda _row: "uuid-worker")
    app = SimpleNamespace(state=SimpleNamespace(**vars(_state(values)), session_manager=SimpleNamespace(get_session_info=get_session_info)))
    create_worker, _stop = agent_launch.worker_hooks(app)
    plan = agent_launch.LaunchPlan(agent_type="claude", model=None, extra_args=[], extra_env={}, opening_prompt="read the task file and do what it says")
    ref = await create_worker(plan, "ses_worker", "job", "/tmp/slot")
    assert ref.session_uuid == "uuid-worker" and writes == expected


@pytest.mark.parametrize("values,helper,expected", [
    (OFF, True, []), (ALL_ABSENT, True, [(True, True)]), (ALL_ABSENT, False, [(True, True)]),
    (HELPERS, True, [(False, True)]), (HELPERS, False, []),
])
def test_an_auto_placed_session_create_that_lands_here_stamps_by_helper(world, writes, values, helper, expected):  # noqa: F811
    world.manager.app.state.ui_preferences_store = _state(values).ui_preferences_store
    out = payload(create(world, placement="auto", **({"helper": True} if helper else {})))
    assert out["placement"]["decision"] == "here" and "helper" not in out
    assert writes == expected


def test_helper_true_on_a_remote_placement_says_ignored_and_the_card_shows_it(world, writes):  # noqa: F811
    world.manager.app.state.ui_preferences_store = _state(HELPERS).ui_preferences_store
    world.view = make_view(9.8, {B: "tower"})
    out = payload(create(world, placement="auto", helper=True))
    assert out["placement"]["decision"] == "remote"
    assert out["helper"] == "ignored" and "this computer" in out["helper_note"]
    assert world.parks[0]["shown"]["helper"] is True
    assert writes == []
    plain = payload(create(world, placement="auto"))
    assert "helper" not in plain and "helper" not in world.parks[1]["shown"]


@pytest.mark.asyncio
async def test_helper_true_on_a_peer_create_says_ignored_and_the_card_shows_it(monkeypatch):
    import json

    from src.core.mcp import beast_mode, federated, session_creators, write_tools
    from src.core.mcp.caller import AgentCaller

    parks = []

    async def find_peer(_name):
        return SimpleNamespace(key="peer-t", label="tower")

    async def create(_peer, _body):
        return {"id": "remote:peer-t:carnivore_x", "working_dir": "/w"}

    async def uid(_manager, _caller):
        return "a" * 32

    async def park(manager, caller, tid, tmux, action, summary, shown, run, *rest, **kw):
        parks.append(shown)
        return await run(True)

    async def live():
        return set()

    monkeypatch.setattr(federated, "find_peer", find_peer)
    monkeypatch.setattr(federated, "create", create)
    monkeypatch.setattr(session_creators, "peer_creator_uid", uid)
    monkeypatch.setattr(write_tools, "park", park)
    monkeypatch.setattr(beast_mode, "approval_skip", lambda _a: False)
    monkeypatch.setattr(write_tools, "_created", {})
    manager = SimpleNamespace(live_ids_now=live)
    caller = AgentCaller("ses_c", "cloude_c", "ses_c")
    out = await write_tools._create_on_peer(manager, caller, "tower", "/w", {}, helper=True)
    body = json.loads(out["content"][0]["text"])
    assert body["helper"] == "ignored" and "this computer" in body["helper_note"] and parks[0]["helper"] is True
    plain = json.loads((await write_tools._create_on_peer(manager, caller, "tower", "/w", {}))["content"][0]["text"])
    assert "helper" not in plain and "helper" not in parks[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("values,expected", BY_MODE)
async def test_peer_create_pane_stamps_its_pane_as_a_helper(monkeypatch, writes, values, expected):  # noqa: F811
    from src.core.crosstalk import directory, peer_create

    async def fake(_request, _body, **_):
        return SimpleNamespace(id="ses_s")

    async def info(session_id=None):
        return _info("ses_s", 7, "carnivore_s", 1)

    monkeypatch.setattr("src.api.session_crud_routes.create_session_with_extra", fake)
    monkeypatch.setattr(directory, "_session_details", lambda ids: {7: ("u-7",)})
    state = _state(values)
    state.session_manager = SimpleNamespace(get_session_info=info)
    out = await peer_create.create_pane(SimpleNamespace(app=SimpleNamespace(state=state)), target_dir="/tmp/x", agent_type="claude",
                                        label=None, model=None, extra_args=[])
    assert out["session_uuid"] == "u-7" and writes == expected
