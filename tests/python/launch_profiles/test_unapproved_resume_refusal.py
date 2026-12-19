
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import resume_prefix_card
from src.config.agent_command import agent_command
from src.config.agents import AgentsConfig
from src.config.launch_profiles import LaunchProfile
from src.core.launch_profiles import resume_preflight
from src.core.launch_profiles import resume_refusal
from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved
from src.core.launch_profiles.resume_refusal import ResumePrefixRefused
from src.core.mcp import pending
from src.core.mcp.common import ToolError

PROFILE = {"id": "oc", "harness": "custom", "label": "opencode", "custom_command": {"script": 'opencode "$@"'},
           "agent": {"process": "opencode", "rules": "opencode", "resume": "opencode --session {id}"}}


def _settings(approved=()):
    block = SimpleNamespace(profiles=[LaunchProfile.model_validate(PROFILE)], approved_resume_prefixes=list(approved))
    return SimpleNamespace(load_auth_config=lambda: SimpleNamespace(launch_profiles=block, agents=AgentsConfig()))


@pytest.fixture
def cards(monkeypatch):
    store = pending.PendingActions()
    monkeypatch.setattr(pending, "_store", store)
    return store


def _app() -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(ResumePrefixNotApproved, resume_prefix_card.refused)
    app.add_exception_handler(ResumePrefixRefused, resume_prefix_card.refused_http)
    return app


def _launch(tmp_path, args, approved):
    return agent_command("oc", agents=AgentsConfig(), profiles=[LaunchProfile.model_validate(PROFILE)],
                         resolve_state_dir=lambda: str(tmp_path), disable_alternate_screen=lambda: False,
                         extra_args=args, approved_resume_prefixes=approved)


def test_launch_command_refuses_unapproved_resumes_when_approved_and_stays_plain_without_a_conversation(tmp_path):
    with pytest.raises(ResumePrefixNotApproved) as refused:
        _launch(tmp_path, ["--resume", "conv-1"], [])
    assert refused.value.prefix == "opencode"
    assert "opencode --session conv-1" in _launch(tmp_path, ["--resume", "conv-1"], ["opencode"])
    assert "--session" not in _launch(tmp_path, [], [])


def test_preflight_only_refuses_a_recorded_conversation_behind_an_unapproved_custom_prefix():
    assert resume_preflight.unapproved_prefix(_settings(), "oc", ["--resume", "conv-1"]) == "opencode"
    assert resume_preflight.unapproved_prefix(_settings(["opencode"]), "oc", ["--resume", "conv-1"]) is None
    assert resume_preflight.unapproved_prefix(_settings(), "oc", []) is None
    assert resume_preflight.unapproved_prefix(_settings(), "claude", ["--resume", "conv-1"]) is None
    assert resume_preflight.unapproved_prefix(_settings(), "codex", ["resume", "conv-1"]) is None
    with pytest.raises(ResumePrefixNotApproved) as refused:
        resume_preflight.refuse_unapproved(_settings(), "oc", ["--resume", "c"], "carnivore_oc")
    assert (refused.value.tmux_name, refused.value.ask) == ("carnivore_oc", True)
    with pytest.raises(ResumePrefixNotApproved) as preview:
        resume_preflight.refuse_unapproved(_settings(), "oc", ["--resume", "c"], ask=False)
    assert preview.value.ask is False


def test_wake_and_recreate_refuse_before_any_manager_is_asked(monkeypatch, cards):
    from src.api import recreate_action, recreate_routes

    row = {"session_uuid": "u-1", "working_dir": "/tmp/x", "model": None, "agent_type": "oc", "claude_session_uuid": "conv-1"}
    facts = {"row": row, "name": "carnivore_oc", "presence": SimpleNamespace(outcome="gone"), "directory": None, "extra_args": ["--resume", "conv-1"]}

    async def gather(*_a, **_k):
        return facts

    async def assemble(f, *_a, **_k):
        return False

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(recreate_routes, "_gather", lambda *a, **k: facts)
    monkeypatch.setattr(recreate_action, "_assemble_extra_args", assemble)
    monkeypatch.setattr(recreate_action, "refuse_held_body", noop, raising=False)
    monkeypatch.setattr("src.api.swarm_switch_routes.refuse_held_body", noop)
    monkeypatch.setattr(recreate_action.project_home, "require_active", noop)
    monkeypatch.setattr("src.config.settings", _settings(), raising=False)
    import src.config as config_pkg
    monkeypatch.setattr(config_pkg, "settings", _settings())

    def manager():
        raise AssertionError("a refused recreate must never reach the session manager")

    async def run():
        return await recreate_action.recreate_by_uuid("u-1", "oc", get_manager=manager)

    with pytest.raises(ResumePrefixRefused) as refused:
        asyncio.run(run())
    assert refused.value.prefix == "opencode" and refused.value.status_code == 409 and len(cards.list()) == 1
    app = _app()

    @app.post("/wake")
    async def wake():
        return await run()

    answer = TestClient(app).post("/wake")
    assert answer.status_code == 409 and answer.json()["code"] == "resume_prefix_not_approved"
    assert answer.json()["approval_id"].startswith("act_") and len(cards.list()) == 1
    TestClient(app).post("/wake")
    assert len(cards.list()) == 1


def test_reopen_batch_reports_the_row_refused_and_carries_on(monkeypatch, cards):
    from src.api import recreate_action, restore_offer_routes

    async def fake(uuid, agent, **_k):
        if uuid == "bad":
            raise resume_refusal.refuse(ResumePrefixNotApproved("agy", tmux_name="carnivore_agy", ask=True))
        return SimpleNamespace(status="started", detail="ok", tmux_session="carnivore_ok")

    monkeypatch.setattr(recreate_action, "recreate_by_uuid", fake)
    jobs = [({"session_uuid": "bad", "kind": "gone", "tmux_name": "carnivore_agy"}, "oc"),
            ({"session_uuid": "good", "kind": "gone", "tmux_name": "carnivore_ok"}, "claude")]
    results = asyncio.run(restore_offer_routes._reopen_all(object(), jobs))
    assert [r["outcome"] for r in results] == [restore_offer_routes.OUTCOME_REFUSED, restore_offer_routes.OUTCOME_REOPENED]
    assert "agy is not approved" in results[0]["detail"] and len(cards.list()) == 1


def test_respawn_route_boundary_answers_409_and_one_card_for_restart(cards):
    from src.api.session_attach_routes import respawn_or_http

    class Manager:
        async def respawn_session(self, name, **_k):
            raise ResumePrefixNotApproved("agy", tmux_name=name, ask=True)

    with pytest.raises(ResumePrefixRefused):
        asyncio.run(respawn_or_http(Manager(), "carnivore_agy"))
    cards._items.clear()

    app = _app()

    @app.post("/respawn")
    async def respawn():
        return await respawn_or_http(Manager(), "carnivore_agy")

    answer = TestClient(app).post("/respawn")
    assert answer.status_code == 409 and answer.json()["code"] == "resume_prefix_not_approved"
    assert len(cards.list()) == 1


def test_mcp_tools_name_the_refusal_and_raise_the_card(cards):
    from src.core.mcp import route_adapters, write_tools

    async def boom():
        raise ResumePrefixNotApproved("agy", tmux_name="carnivore_agy", ask=True)

    with pytest.raises(ToolError) as via:
        asyncio.run(write_tools._via_route(boom()))
    assert "refused (409): resume_prefix_not_approved" in str(via.value) and "agy is not approved" in str(via.value)
    spec = SimpleNamespace(name="session_recreate", redact=False, invoke=lambda _call: boom())
    with pytest.raises(ToolError) as adapted:
        asyncio.run(route_adapters._answer(spec, None))
    assert "resume_prefix_not_approved" in str(adapted.value) and len(cards.list()) == 1

    app = SimpleNamespace(state=SimpleNamespace(session_manager=SimpleNamespace(
        list_session_infos=_infos, respawn_session=lambda *a, **k: boom())))
    with pytest.raises(ToolError) as restart:
        asyncio.run(write_tools._do_restart(app, "ses_1", 5, False, False))
    assert "resume_prefix_not_approved" in str(restart.value)


async def _infos():
    session = SimpleNamespace(id="ses_1", tmux_created_epoch=5)
    return [SimpleNamespace(session=session, host_key="local", tmux_session="carnivore_agy")]


def test_stopped_row_restart_does_not_wrap_the_refusal_as_a_failed_create(monkeypatch):
    from src.core.session_ops import restart as restart_ops

    source = SimpleNamespace(agent_type="oc", launch_record=None, claude_session_uuid="conv-1", working_dir="/tmp/x", model=None,
                             parent_id=1)

    async def account(*_a, **_k):
        return SimpleNamespace(account_id=None)

    async def previous(*_a, **_k):
        return None

    class Manager:
        async def create_session(self, **_k):
            raise ResumePrefixNotApproved("agy", tmux_name="carnivore_agy", ask=True)

    monkeypatch.setattr(restart_ops.restart_seam, "check_relaunch", lambda *a, **k: None)
    monkeypatch.setattr(restart_ops.restart_account, "resolve", account)
    monkeypatch.setattr(restart_ops.copy_prompt_launch, "previous_login", previous)
    app_state = SimpleNamespace(session_manager=Manager())
    with pytest.raises(ResumePrefixNotApproved):
        asyncio.run(restart_ops._create_replacement(app_state, "u-1", source, None, True))


def test_a_row_holding_a_conversation_never_reads_no_conversation_recorded():
    from src.core.session_imported_restart import plan_imported_restart

    row = {"session_uuid": "u", "claude_session_uuid": "conv-1", "working_dir": "/tmp/x", "tmux_name": None}
    kwargs = dict(row_read_ok=True, choice_verdict="accepted", choice_command="agy --conversation conv-1", agent_type="agy-default")
    plan = plan_imported_restart(row, resume_outcome="resumed", **kwargs)
    assert plan.conversation == "resumed" and "no conversation is recorded" not in plan.detail
    blank = plan_imported_restart(row, resume_outcome="unknown", **kwargs)
    assert blank.conversation == "unknown" and "no conversation is recorded" not in blank.detail
    assert plan_imported_restart(row, **kwargs).conversation == "none_recorded"


class _Raises:

    async def respawn_session(self, name, **_k):
        raise ResumePrefixNotApproved("agy", tmux_name=name, ask=True)


def test_background_jobs_skip_the_row_and_raise_the_one_card(cards):
    from src.core.account_switch import agy_rotate, auto_restart

    skipped = []
    ok = asyncio.run(auto_restart._restart(_Raises(), "s", "carnivore_a", [], "acct", None, lambda gate, **k: skipped.append(gate)))
    assert ok is False and skipped == ["resume_prefix_not_approved"] and len(cards.list()) == 1
    info = SimpleNamespace(tmux_session="carnivore_b", session=SimpleNamespace(id="ses_b"))
    assert asyncio.run(agy_rotate._restart_one(_Raises(), None, info)) is False
    assert len(cards.list()) == 1


def test_notification_effects_skip_the_row_and_carry_on(cards, monkeypatch):
    from src.core.notify_caps import effects

    manager = SimpleNamespace(get_session_info=None)

    async def info(_sid):
        return SimpleNamespace(tmux_session="carnivore_h")
    manager.get_session_info = info
    status, body = asyncio.run(effects.reopen(SimpleNamespace(session_manager=_Raises_with(manager)), "ses_h"))
    assert status == 409 and "resume_prefix_not_approved" in body["reason"] and len(cards.list()) == 1


def _Raises_with(manager):
    manager.respawn_session = _Raises().respawn_session
    return manager


def test_the_refusal_sentence_is_plain_for_both_forms():
    raw = ResumePrefixNotApproved("agy")
    assert "agy is not approved" in resume_refusal.plain(raw)
    assert "agy is not approved" in resume_refusal.plain(resume_refusal.refuse(raw))
