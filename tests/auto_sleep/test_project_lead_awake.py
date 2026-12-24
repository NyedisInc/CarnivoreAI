
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.core.db import connect, db_path_for
from tests.test_auto_sleep_sleeper import _add, _config, _run, world  # noqa: F401


@pytest.fixture
def leads_awake(world):  # noqa: F811
    _config(world, auto_sleep={"enabled": True, "leads_sleep": False})


def _seat(w, list_key, uuid):
    with connect(db_path_for(w.state), create=False) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS work_project_roles (list_key TEXT PRIMARY KEY, lead_key TEXT NOT NULL DEFAULT '', "
            "lead_by TEXT NOT NULL DEFAULT '', lead_at REAL NOT NULL DEFAULT 0, ever_led INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID")
        conn.execute("DELETE FROM work_project_roles WHERE list_key = ?", (list_key,))
        if uuid is not None:
            conn.execute("INSERT INTO work_project_roles (list_key, lead_key, lead_by, lead_at, ever_led) VALUES (?, ?, 'pinned', 0, 1)",
                         (list_key, uuid))
        conn.commit()


def _agent(w, uuid, rank="project"):
    with connect(db_path_for(w.state), create=False) as conn:
        row_id = conn.execute("SELECT id FROM sessions WHERE session_uuid = ?", (uuid,)).fetchone()[0]
        conn.execute(
            "INSERT INTO swarm_agents (slug, rank, display_name, job, repo_dir, memory_scope, session_row_id, effort,"
            " character_seed, color_slot, thread_key, state, created_at, updated_at) VALUES"
            " (?, ?, 'A', 'j', '/x', 'local', ?, 'high', 1, 1, ?, 'awake', '2026-09-01T00:00:00Z', '2026-09-01T00:00:00Z')",
            (uuid, rank, row_id, uuid))
        conn.commit()


def test_a_seat_holder_stays_awake_and_a_plain_idle_session_still_sleeps(world, leads_awake):
    lead, lead_uuid = _add(world, 1)
    _, other_uuid = _add(world, 2)
    _seat(world, "7", lead_uuid)
    assert _run(world) == [other_uuid]
    assert world.sleeper.verdict_for(lead).code == "project_lead"


def test_a_lead_change_lets_the_old_lead_sleep_and_a_new_lead_stays_awake(world, leads_awake):
    old, old_uuid = _add(world, 1)
    _seat(world, "7", old_uuid)
    assert _run(world) == []
    assert world.sleeper.verdict_for(old).code == "project_lead"
    new, new_uuid = _add(world, 2)
    _seat(world, "7", new_uuid)
    assert _run(world) == [old_uuid]
    assert world.sleeper.verdict_for(new).code == "project_lead"


def test_the_seat_is_keyed_by_session_uuid_not_the_tmux_name(world, leads_awake):
    sid, uuid = _add(world, 1)
    _seat(world, "7", uuid)
    with connect(db_path_for(world.state), create=False) as conn:
        conn.execute("UPDATE sessions SET tmux_name = 'carnivore_s1' WHERE session_uuid = ?", (uuid,))
        conn.commit()
    assert _run(world) == []
    assert world.calls == []


def test_one_session_leading_two_projects_is_kept_and_the_seat_release_frees_it(world, leads_awake):
    sid, uuid = _add(world, 1)
    _seat(world, "7", uuid)
    _seat(world, "8", uuid)
    assert _run(world) == []
    _seat(world, "7", None)
    assert _run(world) == []
    _seat(world, "8", None)
    assert _run(world) == [uuid]


@pytest.fixture
def swarm_sleep(monkeypatch):
    from src.core.auto_sleep import swarm_rule

    async def sleep_agent(_state, agent_id):
        return SimpleNamespace(status="asleep", session_name=None, code=None)

    monkeypatch.setattr(swarm_rule, "sleep_agent", sleep_agent)


def test_a_swarm_project_agent_is_kept_awake_other_swarm_ranks_are_not(world, leads_awake, swarm_sleep):
    proj, proj_uuid = _add(world, 1, idle_minutes=100000)
    feat, feat_uuid = _add(world, 2, idle_minutes=100000)
    _agent(world, proj_uuid, "project")
    _agent(world, feat_uuid, "feature")
    assert _run(world) == [feat_uuid]
    assert world.sleeper.verdict_for(proj).code == "project_lead"


def test_manual_coffee_still_wins(world):
    sid, uuid = _add(world, 1)
    _config(world, auto_sleep={"enabled": True, "leads_sleep": False, "keep_awake": [uuid]})
    _seat(world, "7", uuid)
    _run(world)
    assert world.sleeper.verdict_for(sid).code == "keep_awake_list"


def test_an_idle_lead_sleeps_by_default(world):
    lead, lead_uuid = _add(world, 1)
    _seat(world, "7", lead_uuid)
    assert _run(world) == [lead_uuid]


def test_a_lead_waits_out_the_normal_idle_limit(world):
    lead, lead_uuid = _add(world, 1, idle_minutes=10)
    _seat(world, "7", lead_uuid)
    assert _run(world) == []
    assert world.sleeper.verdict_for(lead).code == "idle_waiting"


def test_a_swarm_project_agent_waits_the_normal_minutes_not_swarms_shorter_ones(world, swarm_sleep, monkeypatch):
    async def none_parked(manager, names, now):
        pass

    monkeypatch.setattr(world.sleeper, "_park_startup_bodies", none_parked)
    lead, lead_uuid = _add(world, 1, idle_minutes=30)
    late, late_uuid = _add(world, 2, idle_minutes=61)
    feat, feat_uuid = _add(world, 3, idle_minutes=30)
    _agent(world, lead_uuid, "project")
    _agent(world, late_uuid, "project")
    _agent(world, feat_uuid, "feature")
    for sid in (lead, late, feat):
        world.manager._registry.sessions[sid] = SimpleNamespace(tmux_session=world.manager.infos[sid].tmux_session)
    assert _run(world) == [late_uuid, feat_uuid]
    waiting = world.sleeper.verdict_for(lead)
    assert (waiting.code, waiting.threshold_minutes) == ("idle_waiting", 60)


def test_a_lead_with_the_coffee_cup_never_sleeps(world, swarm_sleep):
    seat, seat_uuid = _add(world, 1, idle_minutes=100000)
    proj, proj_uuid = _add(world, 2, idle_minutes=100000)
    _seat(world, "7", seat_uuid)
    _agent(world, proj_uuid, "project")
    _config(world, auto_sleep={"enabled": True, "keep_awake": [seat_uuid, proj_uuid]})
    assert _run(world) == []
    assert {world.sleeper.verdict_for(sid).code for sid in (seat, proj)} == {"keep_awake_list"}
