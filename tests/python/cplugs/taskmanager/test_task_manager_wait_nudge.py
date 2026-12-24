
from __future__ import annotations

import asyncio
import time

from tests.python.cplugs.taskmanager.test_task_manager_routes import app, client, note  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_schedule import env  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_waits import iso, park, runner_at, wait_row

HOUR = 3600.0


def _nudges(env) -> list:
    return [p for p in env.pasted if "past its expected time" in p[1]]


def test_a_wait_past_expect_by_nudges_its_agent_once_and_the_deadline_still_hands_back(client, env):
    note(env.app, "ses_new", "12", 100.0)
    item = env.add(client, text="install the fix")["id"]
    park(env.store, item, expect_by=iso(HOUR))
    assert asyncio.run(runner_at(env, 0.5).run_pass(events=False, checks=False)) == 0 and _nudges(env) == []
    assert asyncio.run(runner_at(env, 1.1).run_pass(events=False, checks=False)) == 1
    sent = _nudges(env)
    assert len(sent) == 1 and sent[0][0] == "ses_new"
    assert "install the fix" in sent[0][1] and "clear it, extend it with a reason, or check it" in sent[0][1]
    assert env.store.item(item)["state"] == "waiting" and wait_row(env.store, item)["nudged_at"] is not None
    asyncio.run(runner_at(env, 1.2).run_pass(events=False, checks=False))
    assert len(_nudges(env)) == 1
    assert asyncio.run(runner_at(env, 2.0).run_pass(events=False, checks=False)) >= 1
    assert env.store.item(item)["state"] == "open" and wait_row(env.store, item)["status"] == "expired"
    assert len(_nudges(env)) == 1
