
from __future__ import annotations

import asyncio
import time
from contextlib import closing

from src.plugins.taskmanager import retell
from src.plugins.taskmanager.rules import CLAUDE
from tests.python.cplugs.taskmanager.test_task_manager_routes import app, client, note  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_schedule import env  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_waits import park

MINUTE, HOUR = 60.0, 3600.0


def _runner(env, seconds: float) -> retell.RetellRunner:
    return retell.RetellRunner(env.ctx, clock=lambda: time.time() + seconds)


def _mark(env, item: int) -> str:
    with closing(env.store._connect(False)) as conn:
        return conn.execute("SELECT retell_mark FROM work_messages WHERE item_id = ? AND author = 'joe' ORDER BY id DESC LIMIT 1", (item,)).fetchone()[0]


def _told(env) -> list:
    return list(env.pasted)


def test_the_server_tells_when_the_browser_did_not_and_retells_until_the_agent_acts(client, env):
    note(env.app, "ses_new", "12", 100.0)
    item = env.add(client)["id"]
    env.store.post(item, "go ahead with the first one", actor="joe")
    assert _mark(env, item) == "pending"
    assert asyncio.run(_runner(env, 30).run_pass()) == 0 and env.pasted == []
    assert asyncio.run(_runner(env, MINUTE + 5).run_pass()) == 1
    assert [target for target, _ in env.pasted] == ["ses_new"]
    assert asyncio.run(_runner(env, MINUTE + 10).run_pass()) == 0 and len(env.pasted) == 1
    assert asyncio.run(_runner(env, 10 * MINUTE + 5).run_pass()) == 1
    assert len(env.pasted) == 2 and "reminder 1 of 3" in env.pasted[1][1] and f"item {item}" in env.pasted[1][1]
    env.store.post(item, "on it", actor=CLAUDE)
    assert asyncio.run(_runner(env, HOUR + 5).run_pass()) == 0
    assert len(env.pasted) == 2 and _mark(env, item) == "acted"


def test_a_tell_the_browser_already_landed_is_not_sent_twice(client, env):
    note(env.app, "ses_new", "12", 100.0)
    item = env.add(client)["id"]
    env.store.post(item, "yes", actor="joe")
    env.store.record_send(["12"], env.store.current_cursor(), "")
    assert asyncio.run(_runner(env, MINUTE + 5).run_pass()) == 1
    assert env.pasted == []
    assert asyncio.run(_runner(env, 10 * MINUTE + 5).run_pass()) == 1
    assert len(env.pasted) == 1 and "reminder 1 of 3" in env.pasted[0][1]


def test_the_backoff_is_bounded_and_the_end_is_recorded(client, env):
    note(env.app, "ses_new", "12", 100.0)
    item = env.add(client)["id"]
    env.store.post(item, "please do it", actor="joe")
    for seconds in (MINUTE + 5, 10 * MINUTE + 5, HOUR + 5, 4 * HOUR + 5):
        assert asyncio.run(_runner(env, seconds).run_pass()) == 1
    assert len(env.pasted) == 4 and _mark(env, item) == "exhausted"
    assert asyncio.run(_runner(env, 30 * HOUR).run_pass()) == 0 and len(env.pasted) == 4


def test_a_waiting_item_is_told_too(client, env):
    note(env.app, "ses_new", "12", 100.0)
    item = env.add(client)["id"]
    park(env.store, item)
    env.store.post(item, "the install is done, go on", actor="joe")
    assert env.store.item(item)["state"] == "waiting"
    assert asyncio.run(_runner(env, MINUTE + 5).run_pass()) == 1
    assert len(env.pasted) == 1 and f"{item}" in env.pasted[0][1]


def test_a_done_item_is_never_retold(client, env):
    note(env.app, "ses_new", "12", 100.0)
    item = env.add(client)["id"]
    env.store.post(item, "ok, thanks", actor="joe")
    env.store.update(item, actor="joe", state="done")
    assert asyncio.run(_runner(env, MINUTE + 5).run_pass()) == 0 and env.pasted == []


def test_one_set_of_system_author_keys_serves_the_guards_and_the_retell():
    from src.plugins.taskmanager import owner_guards, retell_rows, rules
    assert owner_guards._SYSTEM_KEYS == rules.SYSTEM_AUTHOR_KEYS and "system" in rules.SYSTEM_AUTHOR_KEYS
    assert retell_rows.SYSTEM_AUTHOR_KEYS is rules.SYSTEM_AUTHOR_KEYS
