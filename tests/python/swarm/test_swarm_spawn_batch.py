
from __future__ import annotations

import asyncio
import json

import pytest

from src.core.mcp import beast_mode, swarm_tools, write_tools
from src.core.mcp.common import ToolError
from src.core.swarm import spawn


class _View:

    def fresh(self) -> "_View":
        return self


@pytest.fixture
def faked(monkeypatch):
    started, parks = [], []

    async def prepare(view, caller, args):
        if args.get("job") == "bad":
            raise spawn.SpawnRefused("job is required")
        return {"request": {"rank": args["rank"], "job": args["job"]}, "target": None, "parent": {"display_name": "Lead"}}

    async def run(view, caller, plan):
        started.append(plan["request"]["job"])
        return {"agent_id": len(started), "state": "awake"}

    def owner_summary(plan):
        return f"swarm_spawn {plan['request']['rank']}: {plan['request']['job']}"

    def park_with(decision):
        async def park(manager, caller, target_id, target_tmux, action, summary, args, go, *a, **k):
            parks.append({"action": action, "summary": summary, "args": args})
            if decision == "deny":
                raise ToolError("the owner denied this action")
            return await go(True)
        return park

    monkeypatch.setattr(spawn, "prepare", prepare)
    monkeypatch.setattr(spawn, "run", run)
    monkeypatch.setattr(spawn, "owner_summary", owner_summary)
    monkeypatch.setattr(beast_mode, "approval_skip", lambda *a, **k: False)
    return started, parks, lambda decision: monkeypatch.setattr(write_tools, "park", park_with(decision))


def _call(items):
    caller = type("C", (), {"current_session_id": "ses_lead", "tmux_name": "carnivore_lead"})()
    return asyncio.run(swarm_tools.swarm_spawn(_View(), caller, {"spawns": items}))


def _answer(result) -> dict:
    return json.loads(result["content"][0]["text"])


def test_a_batch_of_three_spawns_parks_one_approval_and_approve_starts_all_three(faked):
    started, parks, decide = faked
    decide("approve")
    jobs = [{"job": j, "goal": "g", "task_type": "t", "rank": "task"} for j in ("one", "two", "three")]
    out = _answer(_call(jobs + [{"job": "bad", "rank": "task"}]))
    assert len(parks) == 1 and parks[0]["action"] == "swarm_spawn"
    assert all(j in parks[0]["summary"] for j in ("one", "two", "three")) and len(parks[0]["args"]["spawns"]) == 3
    assert started == ["one", "two", "three"]
    assert [s["index"] for s in out["spawns"]] == [0, 1, 2, 3] and "refused" in out["spawns"][3]


def test_deny_starts_none_of_the_batch(faked):
    started, parks, decide = faked
    decide("deny")
    with pytest.raises(ToolError):
        _call([{"job": j, "goal": "g", "task_type": "t", "rank": "task"} for j in ("one", "two", "three")])
    assert len(parks) == 1 and started == []
