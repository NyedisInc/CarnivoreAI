
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api import session_rotate_routes as routes
from src.core.mcp import session_control_tools as tool
from src.core.mcp.caller import AgentCaller
from src.core.session_rotate import live_ports
from src.core.session_rotate.jobs import JobStore
from src.core.session_rotate.live_ports import LivePorts
from src.core.session_rotate.model import RotateJob
from src.core.session_rotate.ports import SendRefused
from src.core.sessions.guarded_paste import GateOptions, PasteRefused
from tests.python.session_rotate.fakes import FAST, FakeClock, FakeSession

STORED = "carnivore_real"


class Manager:

    def __init__(self, status: str = "idle") -> None:
        self.status, self.uuid_calls = status, []
        self._registry = SimpleNamespace(backends={})

    async def get_session_info(self, session_id):
        return SimpleNamespace(agent_family="claude", activity_status=self.status, tmux_session=STORED,
                               session=SimpleNamespace(id="ses_1", working_dir="/work"))

    def claude_uuid_for_tmux_name(self, name):
        self.uuid_calls.append(name)
        return "conv-1"


def _ports(manager=None) -> LivePorts:
    return LivePorts(SimpleNamespace(session_manager=manager or Manager()), "ses_typed")


def test_facts_read_the_conversation_by_the_stored_tmux_name_not_the_typed_id():
    manager = Manager()
    facts = asyncio.run(_ports(manager).facts())
    assert manager.uuid_calls == [STORED]
    assert (facts.family, facts.live, facts.remote, facts.tmux_name, facts.working_dir, facts.conversation_id) == (
        "claude", True, False, STORED, "/work", "conv-1")


def test_send_is_a_guarded_paste_at_an_idle_prompt_that_carries_the_job_id(monkeypatch):
    seen = {}

    async def fake_paste(app_state, session_id, text, options):
        seen.update(session_id=session_id, text=text, options=options)

    monkeypatch.setattr(live_ports.guarded_paste, "paste_through_gates", fake_paste)
    ports = _ports()
    ports.bind_job("job-9")
    asyncio.run(ports.send("/clear"))
    opts: GateOptions = seen["options"]
    assert (seen["session_id"], seen["text"], opts.idle_only, opts.fresh_dialog_check, opts.rotation_job) == ("ses_typed", "/clear", True, True, "job-9")


def test_a_paste_refusal_becomes_a_send_refusal_that_keeps_the_retry_safety(monkeypatch):
    async def refuse(*_a, **_k):
        raise PasteRefused("pane_dialog_open", "a dialog is open", "ses_typed")

    monkeypatch.setattr(live_ports.guarded_paste, "paste_through_gates", refuse)
    with pytest.raises(SendRefused) as caught:
        asyncio.run(_ports().send("x"))
    assert (caught.value.code, caught.value.nothing_landed) == ("pane_dialog_open", True)


def test_nothing_running_is_asked_by_the_stored_tmux_name(monkeypatch):
    asked = []

    async def gate(manager, tmux_name):
        asked.append(tmux_name)
        return True

    monkeypatch.setattr(live_ports, "nothing_running", gate)
    assert asyncio.run(_ports().nothing_running()) is True
    assert asked == [STORED]


@pytest.mark.parametrize("quiet, settled, want", [(False, True, False), (True, False, False), (True, True, True)])
def test_the_fresh_quiet_reading_needs_nothing_running_and_a_settled_empty_prompt(monkeypatch, quiet, settled, want):
    async def gate(*_a):
        return quiet

    async def settle(*_a, **_k):
        return settled

    monkeypatch.setattr(live_ports, "nothing_running", gate)
    monkeypatch.setattr(live_ports, "settled_at_empty_prompt", settle)
    assert asyncio.run(_ports().confirm_quiet_now()) is want


def test_the_prompt_must_be_in_the_new_transcript_a_busy_reading_is_not_enough(tmp_path, monkeypatch):
    transcript = tmp_path / "new.jsonl"
    ports = _ports(Manager(status="working"))

    async def where(_id, _wd):
        return transcript if transcript.exists() else None

    monkeypatch.setattr(ports, "transcript_path", where)
    assert asyncio.run(ports.prompt_took("conv-2", "rotation abc", "/work")) is False
    transcript.write_text('{"text": "other"}\n')
    assert asyncio.run(ports.prompt_took("conv-2", "rotation abc", "/work")) is False
    transcript.write_text('{"text": "[rotation abc] read the handoff"}\n')
    assert asyncio.run(ports.prompt_took("conv-2", "rotation abc", "/work")) is True


def test_the_one_job_lock_is_shared_by_a_tmux_name_call_and_an_id_call(tmp_path):
    clock = FakeClock()
    session, store = FakeSession(working_dir=tmp_path, clock=clock), JobStore()

    async def go():
        first = await routes.start_rotation(None, "ses_1", routes.RotateBody(), store=store, ports=session, timings=FAST, clock=clock.clock())
        with pytest.raises(HTTPException) as caught:
            await routes.start_rotation(None, "carnivore_fake", routes.RotateBody(), store=store, ports=session, timings=FAST, clock=clock.clock())
        await asyncio.gather(*store.tasks)
        return first, caught.value

    first, refusal = asyncio.run(go())
    assert refusal.status_code == 409 and refusal.detail["code"] == "rotate_in_progress"
    assert len(store.jobs) == 1 and first.lock_key == "carnivore_fake"


class _ToolWorld:

    def __init__(self, monkeypatch, caller_tmux: str) -> None:
        from src.core.mcp import federated, session_target, write_tools

        self.calls = []
        info = SimpleNamespace(tmux_session=STORED, session=SimpleNamespace(id="ses_1"))

        async def live_info(_m, _a, _t):
            return info

        async def start(_state, session_id, body, *, self_rotation=False, **_k):
            self.calls.append((session_id, body, self_rotation))
            return RotateJob(job_id="j1", session_id=session_id, started_at=1.0)

        async def gate(_m, _caller, _info, _action, _summary, _args, run, **_k):
            self.gated = True
            return await run(True)

        self.gated = False
        monkeypatch.setattr(session_target, "live_info", live_info)
        monkeypatch.setattr(federated, "is_remote", lambda _i: False)
        monkeypatch.setattr(tool.ra, "route_request", lambda _m: SimpleNamespace(app=SimpleNamespace(state=None)))
        monkeypatch.setattr(routes, "start_rotation", start)
        monkeypatch.setattr(write_tools, "_gated", gate)
        self.caller = AgentCaller("ses_c", caller_tmux, "ses_c")

    def run(self, args: dict) -> dict:
        return asyncio.run(tool.session_rotate(object(), self.caller, args))


def test_a_session_rotating_itself_is_known_from_the_callers_identity_and_does_not_wait(monkeypatch):
    world = _ToolWorld(monkeypatch, caller_tmux=STORED)
    world.run({"target": STORED, "handoff_path": ".claude/h.md"})
    session_id, body, self_rotation = world.calls[0]
    assert (session_id, self_rotation, body.wait, body.handoff_path) == ("ses_1", True, False, ".claude/h.md")


def test_another_sessions_rotation_waits_for_the_result_and_is_not_a_self_rotation(monkeypatch):
    world = _ToolWorld(monkeypatch, caller_tmux="carnivore_someone_else")
    world.run({"target": STORED})
    _session_id, body, self_rotation = world.calls[0]
    assert (self_rotation, body.wait, world.gated) == (False, True, True)


def test_no_request_field_can_claim_a_self_rotation():
    assert "self_rotation" not in routes.RotateBody.model_fields
