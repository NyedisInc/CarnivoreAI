
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from src.core.launch_profiles import resume_refusal
from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved
from src.core.mcp import pending
from src.plugins.taskmanager.roles import lead, route


def test_lost_session_still_hands_its_tasks_to_the_lead_when_the_wake_is_refused(monkeypatch):
    cards = pending.PendingActions()
    monkeypatch.setattr(pending, "_store", cards)

    async def wake(_uuid):
        raise resume_refusal.refuse(ResumePrefixNotApproved("agy", tmux_name="carnivore_t", ask=True))

    async def none(*_a, **_k):
        return None

    async def asleep(*_a, **_k):
        return True
    monkeypatch.setattr(route, "_swarm_agent", none)
    monkeypatch.setattr(lead, "fallback_agent_id", lambda _k: None)
    monkeypatch.setattr(route.session_bring_up, "find_live", none)
    monkeypatch.setattr(route.session_bring_up, "is_asleep", asleep)
    ops = SimpleNamespace(wake=wake)
    ctx = SimpleNamespace(sessions=ops)
    found = asyncio.run(route.resolve(ctx, "u-asleep"))
    assert found.outcome == route.WAKE_FAILED and len(cards.list()) == 1
