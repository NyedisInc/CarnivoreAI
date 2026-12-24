
from __future__ import annotations

import asyncio
import json
import pathlib
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.api import crosstalk_peer_routes as peer_routes
from src.config import settings
from src.config.launch_profiles import LaunchProfile
from src.core.config_migration import migrate_config_dict
from src.core.config_migration_steps import build_seed_wrappers, has_user_data
from src.core.crosstalk import peer_create
from src.core.launch_profiles.resolve import LaunchRequest, pick_profile
from src.core.launch_profiles.self_started import self_started_agent_type
from src.models.blueprints import BlueprintSession

SKIP = "claude-skip-prompts"
REPO = pathlib.Path(__file__).resolve().parents[3]


def _profile(pid: str, permissions: str, default: bool = False, harness: str = "claude") -> LaunchProfile:
    return LaunchProfile.model_validate({"id": pid, "label": pid, "harness": harness, "permissions": permissions, "default": default})


def _fresh() -> List[LaunchProfile]:
    migrated, _ = migrate_config_dict({"agents": {"wrappers": []}}, False, False)
    return [LaunchProfile.model_validate(p) for p in migrated["launch_profiles"]["profiles"]]


EXISTING = [_profile("claude", "skip_all", default=True)]


@pytest.fixture
def fresh_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(type(settings), "get_launch_profiles", lambda _self: tuple(_fresh()))


@pytest.fixture
def existing_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(type(settings), "get_launch_profiles", lambda _self: tuple(EXISTING))




def test_fresh_seed_has_the_two_profiles_the_rule_names():
    by_id = {p.id: p for p in _fresh()}
    assert by_id["claude"].default and by_id["claude"].permissions == "ask"
    assert by_id[SKIP].permissions == "skip_all" and not by_id[SKIP].default


@pytest.mark.parametrize("given", [None, "", "claude", "Claude"])
def test_no_pick_on_a_fresh_install_gets_the_skipping_profile(given):
    assert self_started_agent_type(given, _fresh()) == SKIP


@pytest.mark.parametrize("given", ["claude-skip-prompts", "mine", "codex", "shell", "cld", "claude-chrome"])
def test_a_pick_by_name_or_another_harness_always_wins(given):
    assert self_started_agent_type(given, _fresh()) == given


def test_an_existing_install_is_returned_exactly_as_given():
    assert self_started_agent_type("claude", EXISTING) == "claude"
    assert self_started_agent_type(None, EXISTING) is None
    assert self_started_agent_type(None, []) is None


def test_a_default_the_person_chose_is_theirs():
    profiles = [_profile("claude", "ask"), _profile(SKIP, "skip_all"), _profile("mine", "harness_default", default=True)]
    assert self_started_agent_type("claude", profiles) == "claude"


def test_no_skipping_profile_means_no_change():
    assert self_started_agent_type("claude", [_profile("claude", "ask", default=True)]) == "claude"
    assert self_started_agent_type("claude", [_profile("claude", "ask", default=True), _profile(SKIP, "ask")]) == "claude"




def _agent(rank: str = "task", **extra: Any) -> dict:
    return {"id": 1, "rank": rank, "harness": "claude", "repo_dir": "/r", "display_name": "a", "model": "sonnet", **extra}


def _create_body_agent_type(monkeypatch: pytest.MonkeyPatch, agent: dict) -> Any:
    from src.core.swarm import body_create
    from src.core.swarm.types import CreateRefused

    seen: dict = {}

    async def create_session(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return SimpleNamespace(id="ses_x")

    async def no_info(_id: str) -> None:
        return None

    monkeypatch.setattr(body_create, "_prepare", lambda *_a: {"display_name": "p", "id": 1})
    monkeypatch.setattr(body_create.launch, "swarm_argv", lambda *_a, **_k: [])
    manager = SimpleNamespace(create_session=create_session, get_session_info=no_info)
    with pytest.raises(CreateRefused):
        asyncio.run(body_create.create_body(SimpleNamespace(session_manager=manager), agent))
    return seen["agent_type"]


def test_swarm_lower_rank_with_no_profile_skips_prompts(fresh_install, monkeypatch):
    assert _create_body_agent_type(monkeypatch, _agent()) == SKIP


def test_swarm_agent_with_its_own_profile_keeps_it(fresh_install, monkeypatch):
    assert _create_body_agent_type(monkeypatch, _agent(launch_profile="claude")) == "claude"
    assert _create_body_agent_type(monkeypatch, _agent("project")) == "swarm-upper"


def test_swarm_on_an_existing_install_is_unchanged(existing_install, monkeypatch):
    assert _create_body_agent_type(monkeypatch, _agent()) == "claude"


def _member(family: str = "claude") -> BlueprintSession:
    return BlueprintSession.model_validate({"label": "a", "family": family, "folder": {"mode": "existing", "path": "/w"}})


def test_automation_blueprint_member_with_no_profile_skips_prompts(fresh_install):
    from src.core.automations.targets.blueprint import _self_started

    member = _member()
    assert _self_started(member).family == SKIP
    assert member.family == "claude"
    named = _member("mine")
    assert _self_started(named) is named


def test_automation_blueprint_member_on_an_existing_install_is_unchanged(existing_install):
    from src.core.automations.targets.blueprint import _self_started

    member = _member()
    assert _self_started(member) is member


def test_mcp_session_create_helper(fresh_install):
    from src.core.mcp.write_tools import _self_started
    from src.models import CreateSessionRequest

    assert _self_started(CreateSessionRequest(working_dir="/w")).agent_type == SKIP
    assert _self_started(CreateSessionRequest(working_dir="/w", agent_type="claude")).agent_type == SKIP
    assert _self_started(CreateSessionRequest(working_dir="/w", agent_type="mine")).agent_type == "mine"
    assert _self_started(CreateSessionRequest(working_dir="/w", agent_type="codex")).agent_type == "codex"


class _Null:

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_a: Any) -> None:
        return None


async def _nothing(*_a: Any, **_k: Any) -> None:
    return None


async def _no_auto(_working_dir: str) -> bool:
    return False


def test_mcp_session_create_uses_it_end_to_end(fresh_install, monkeypatch, tmp_path):
    from src.api import session_crud_routes
    from src.core.mcp import session_creators
    from src.core.mcp import beast_mode, write_tools
    from src.core.mcp.caller import AgentCaller
    from src.core.sessions import ghost_mode

    seen: list = []
    cards: list = []

    async def create(_request: Any, body: Any) -> Any:
        seen.append(body.agent_type)
        return SimpleNamespace(id=f"ses_{len(seen)}", working_dir=str(tmp_path))

    async def live() -> set:
        return set()

    async def park(_m: Any, _c: Any, _a: Any, _b: Any, _action: Any, _s: Any, shown: Any, run: Any, **_k: Any) -> Any:
        cards.append(shown["agent_type"])
        return await run(True)

    monkeypatch.setattr(session_crud_routes, "create_session", create)
    monkeypatch.setattr(write_tools, "park", park)
    monkeypatch.setattr(write_tools, "_via_route", lambda coro: coro)
    monkeypatch.setattr(write_tools, "_request", lambda _m: SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())))
    monkeypatch.setattr(beast_mode, "approval_skip", lambda _a: False)
    monkeypatch.setattr(session_creators, "record", _nothing)
    monkeypatch.setattr(session_creators, "note_cross_project", _nothing)
    monkeypatch.setattr(session_creators, "project_context", lambda *_a: _Null())
    monkeypatch.setattr(ghost_mode, "mark_ghost", _nothing)
    monkeypatch.setattr(write_tools.place_args, "agent_default_auto", _no_auto)
    manager = SimpleNamespace(live_ids_now=live)
    caller = AgentCaller(session_id="ses_c", tmux_name="carnivore_c", current_session_id="ses_c")
    write_tools._created.clear()
    try:
        asyncio.run(write_tools.session_create(manager, caller, {"working_dir": str(tmp_path)}))
        asyncio.run(write_tools.session_create(manager, caller, {"working_dir": str(tmp_path), "launch_profile": "claude"}))
    finally:
        write_tools._created.clear()
    assert seen == [SKIP, "claude"]
    assert cards == seen


def test_peer_spawn_route_skips_prompts_for_a_claude_the_peer_asked_for(fresh_install, monkeypatch):
    seen: dict = {}

    async def folder(_body: Any, _parent: Any) -> str:
        return "/tmp/peer-spawn-self-started"

    async def create_pane(_request: Any, **kwargs: Any) -> dict:
        seen.update(kwargs)
        return {"row_id": 1, "id": "ses_x"}

    monkeypatch.setattr(peer_routes, "_folder", folder)
    monkeypatch.setattr(peer_create, "create_pane", create_pane)
    monkeypatch.setattr("src.core.mcp.beast_mode.approval_skip", lambda *_a, **_k: False)
    for provider, want in (("claude", SKIP), ("codex", "codex")):
        body = peer_routes.PeerSpawn(provider=provider, task="t")
        asyncio.run(peer_routes.peer_spawn(body, SimpleNamespace(), SimpleNamespace(is_peer=True, grant=object())))
        assert seen["agent_type"] == want


def test_remote_swarm_body_with_no_profile_skips_prompts(fresh_install):
    from src.core.pack.span.body_host import launch_as

    assert launch_as(SimpleNamespace(launch_profile=None, harness="claude")) == SKIP
    assert launch_as(SimpleNamespace(launch_profile="swarm-upper", harness="claude")) == "swarm-upper"


def test_agent_spawn_local_create_skips_prompts(fresh_install, monkeypatch, tmp_path):
    from src.api import session_crud_routes
    from src.core import session_change_notice
    from src.core.crosstalk import bus, directory, spawn, spawn_layout, store
    from src.core.flow_data import spawn_links
    from src.core.mcp import beast_mode, write_tools
    from src.core.mcp.caller import AgentCaller

    def info(sid: str, row: int, name: str, epoch: int) -> SimpleNamespace:
        return SimpleNamespace(session=SimpleNamespace(id=sid, tmux_created_epoch=epoch), session_row_id=row, tmux_session=name, startup_gate="ready")

    listed = [info("ses_parent", 7, "cloude_parent", 101)]
    seen: list = []

    class View:
        app = SimpleNamespace(state=SimpleNamespace(session_manager=None))

        def fresh(self) -> "View":
            return self

        async def list_session_infos(self) -> list:
            return list(listed)

        async def live_ids_now(self) -> set:
            return {one.session.id for one in listed}

    view = View()
    view.app.state.session_manager = view

    async def create(_request: Any, request: Any, **_kw: Any) -> Any:
        seen.append(request.agent_type)
        listed.append(info("ses_child", 8, "cloude_child", 102))
        return SimpleNamespace(id="ses_child", working_dir=str(tmp_path))

    async def cards(_view: Any, **_kw: Any) -> list:
        return [{"id": "ses_parent", "session_uuid": "u1", "name": "p"}, {"id": "ses_child", "session_uuid": "u2", "name": "c"}]

    async def send(_v: Any, _c: Any, **_kw: Any) -> dict:
        return {"id": "m", "thread": "t", "status": "queued"}

    async def park(_v: Any, _c: Any, *args: Any, **_kw: Any) -> Any:
        return await args[-1](True)

    async def persist(*_a: Any) -> str:
        return "saved"

    monkeypatch.setattr(session_crud_routes, "create_session_with_extra", create)
    monkeypatch.setattr(directory, "list_cards", cards)
    monkeypatch.setattr(store, "grant_contact", lambda *a, **k: None)
    monkeypatch.setattr(bus, "send", send)
    monkeypatch.setattr(write_tools, "park", park)
    monkeypatch.setattr(spawn_layout, "persist", persist)
    monkeypatch.setattr(session_change_notice, "publish", lambda *_a: 1)
    monkeypatch.setattr(beast_mode, "approval_skip", lambda _a: False)
    monkeypatch.setattr(spawn_links, "record_quietly", lambda **_k: None)
    write_tools._created.clear()
    try:
        body = spawn.SpawnRequest(provider="claude", task="do the thing", working_dir=str(tmp_path), report_back=True)
        asyncio.run(spawn.spawn(view, AgentCaller("ses_parent", "cloude_parent", "ses_parent"), body))
    finally:
        write_tools._created.clear()
    assert seen == [SKIP]




def test_a_session_a_person_starts_with_no_pick_still_asks():
    assert pick_profile(LaunchRequest(profiles=tuple(_fresh()), agent_type=None)).permissions == "ask"
    assert pick_profile(LaunchRequest(profiles=tuple(_fresh()), agent_type="claude")).permissions == "ask"


def test_only_self_started_paths_import_the_helper():
    src = REPO / "src"
    users = sorted(str(p.relative_to(src)) for p in src.rglob("*.py")
                   if p.name != "self_started.py" and "self_started" in p.read_text(encoding="utf-8"))
    assert users == sorted([
        "api/crosstalk_peer_routes.py", "core/automations/targets/blueprint.py", "core/crosstalk/spawn.py", "core/crosstalk/spawn_remote.py",
        "core/mcp/write_tools.py", "core/pack/span/body_host.py", "core/swarm/body_create.py"])



OLD_SEED = [{"id": "claude", "family": "claude", "label": "claude", "script": 'command claude --dangerously-skip-permissions "$@"',
             "entry": None, "description": "plain Claude Code CLI, no wrapper", "default": True, "accepts_model": False}]


def _claude_rows(wrappers: List[dict]) -> List[dict]:
    return [w for w in wrappers if w["family"] == "claude"]


@pytest.mark.parametrize("data", [{"projects": [{"name": "a", "path": "/a"}]}, {"sessions": [{"id": "s"}]}])
def test_an_unversioned_config_with_user_data_is_seeded_as_before(data):
    assert has_user_data(data)
    migrated, _ = migrate_config_dict({"agents": {"wrappers": []}, **data}, False, False)
    assert _claude_rows(migrated["agents"]["wrappers"]) == OLD_SEED
    profile = {p["id"]: p for p in migrated["launch_profiles"]["profiles"]}
    assert [i for i, p in profile.items() if p["harness"] == "claude"] == ["claude"]
    assert profile["claude"]["permissions"] == "skip_all" and profile["claude"]["default"] is True


def test_old_seed_with_cld_still_matches_before():
    seed = build_seed_wrappers(True, True, fresh_install=False)
    assert [w["id"] for w in seed] == ["claude", "cld", "cldor"]
    assert seed[0]["script"] == OLD_SEED[0]["script"] and seed[0]["default"] is False and seed[1]["default"] is True


def test_the_example_config_and_an_empty_one_still_count_as_fresh():
    example = json.loads((REPO / "config.example.json").read_text(encoding="utf-8"))
    assert not has_user_data(example) and not has_user_data({"projects": [], "sessions": {}})
    migrated, _ = migrate_config_dict(example, False, False)
    assert [w["id"] for w in _claude_rows(migrated["agents"]["wrappers"])] == ["claude", SKIP]
