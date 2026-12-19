
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.core.attention.evidence import STATE_BUSY, STATE_DONE_IDLE
from src.core.notifications.sources import agent_update
from src.core.notify_caps import effects
from src.core.sessions import auto_agent_update as auto
from src.core.ui_preferences_store import UiPreferencesStore

ROWS = {
    "ses_idle": ("idle", STATE_DONE_IDLE, True, True),
    "ses_unread": ("finished_unread", STATE_DONE_IDLE, True, True),
    "ses_working": ("working", STATE_BUSY, True, True),
    "ses_question": ("question", STATE_BUSY, True, True),
    "ses_draft": ("idle", STATE_DONE_IDLE, False, True),
    "ses_bgjob": ("idle", STATE_DONE_IDLE, True, False),
}


@pytest.fixture()
def rig(monkeypatch, tmp_path):
    auto.forget_for_tests()

    class Manager:
        async def get_session_info(self, sid):
            row = ROWS.get(sid)
            return SimpleNamespace(session=SimpleNamespace(id=sid), activity_status=row[0], tmux_session="t_" + sid) if row else None

    def observe(sid):
        if sid not in ROWS:
            return None
        evidence = SimpleNamespace(agent_family=None, registry=SimpleNamespace(known=True, pid=1, version=(2, 1, 1)), background_open=0)
        return SimpleNamespace(stale=False, revision=1, evidence=evidence, verdict=SimpleNamespace(state=ROWS[sid][1]))

    watcher = SimpleNamespace(observation_for=observe, observed_session_ids=lambda: list(ROWS))
    for target in ("src.core.sessions.auto_agent_update.watcher_of", "src.core.attention.fresh_observation.watcher_of"):
        monkeypatch.setattr(target, lambda _m: watcher)
    monkeypatch.setattr(agent_update, "agent_update_status", lambda pid, registry_version: SimpleNamespace(ready=True, installed="2.1.9"))
    monkeypatch.setattr(effects, "FRESH_WAIT_SECONDS", 0)
    monkeypatch.setattr("src.core.attention.background_claims.standing_background_claims", lambda _e: 0)
    monkeypatch.setattr("src.core.attention.workflow_activity.workflow_active", lambda _e: None)

    async def fake_nothing_running(_m, tmux):
        return ROWS[tmux[2:]][3]

    monkeypatch.setattr(auto, "nothing_running", fake_nothing_running)
    calls = []

    async def fake_respawn(_m, name, **kw):
        calls.append((name, kw))
        return {"ok": True}

    import src.api.session_attach_routes as routes
    monkeypatch.setattr(routes, "respawn_or_http", fake_respawn)
    config = tmp_path / "config.json"
    config.write_text("{}")
    store = UiPreferencesStore(lambda: config)
    state = SimpleNamespace(session_manager=Manager(), ui_preferences_store=store)
    return state, calls, store


async def _empty_box(_manager, info):
    return ROWS[info.session.id][2]


def run(state):
    return asyncio.run(auto.run_pass(state, at_rest_prompt=_empty_box))


def test_idle_and_unread_sessions_restart_once_with_the_card_presses_arguments(rig):
    state, calls, _ = rig
    assert run(state) == 2
    assert sorted(name for name, _ in calls) == ["t_ses_idle", "t_ses_unread"]
    assert all(kw == {"live_restart_confirmed": True, "require_agent_resume": True, "live_restart_reason": "agent_update"} for _, kw in calls)


def test_working_question_draft_and_background_job_sessions_are_left_alone(rig):
    state, calls, _ = rig
    run(state)
    left = {name for name, _ in calls}
    assert left.isdisjoint({"t_ses_working", "t_ses_question", "t_ses_draft", "t_ses_bgjob"})


def test_the_setting_off_disables_it(rig):
    state, calls, store = rig
    assert store.update({"auto_agent_update": False}).status == "committed"
    assert run(state) == 0 and calls == []
    store.update({"auto_agent_update": None})
    assert run(state) == 2


def test_no_second_restart_for_the_same_version_but_a_skipped_session_is_retried(rig):
    state, calls, _ = rig
    assert run(state) == 2
    assert run(state) == 0 and len(calls) == 2
    ROWS_DRAFT = ROWS["ses_draft"]
    try:
        ROWS["ses_draft"] = ("idle", STATE_DONE_IDLE, True, True)
        assert run(state) == 1 and calls[-1][0] == "t_ses_draft"
    finally:
        ROWS["ses_draft"] = ROWS_DRAFT


def test_a_newer_installed_version_is_news_again(rig, monkeypatch):
    state, calls, _ = rig
    run(state)
    monkeypatch.setattr(agent_update, "agent_update_status", lambda pid, registry_version: SimpleNamespace(ready=True, installed="2.1.10"))
    assert run(state) == 2 and len(calls) == 4


def test_a_draft_typed_during_the_restart_wait_is_not_killed(rig):
    state, calls, _ = rig
    reads = {}

    async def box_fills_after_first_look(_manager, info):
        sid = info.session.id
        reads[sid] = reads.get(sid, 0) + 1
        return await _empty_box(_manager, info) and not (sid == "ses_idle" and reads[sid] > 1)

    assert asyncio.run(auto.run_pass(state, at_rest_prompt=box_fills_after_first_look)) == 1
    assert [name for name, _ in calls] == ["t_ses_unread"]
    assert run(state) == 1 and calls[-1][0] == "t_ses_idle"


def test_a_remote_session_is_never_touched(rig, monkeypatch):
    state, calls, _ = rig
    remote = "remote:peer-ab:ses_1"
    monkeypatch.setattr(auto, "stale_sessions", lambda _w: ("2.1.9", [(remote, (2, 1, 1))]))
    assert run(state) == 0 and calls == []


def test_handed_over_memory_drops_sessions_no_longer_stale(rig, monkeypatch):
    state, _, _ = rig
    run(state)
    assert set(auto._HANDED_OVER) == {"ses_idle", "ses_unread"}
    monkeypatch.setattr(auto, "stale_sessions", lambda _w: ("2.1.9", []))
    run(state)
    assert auto._HANDED_OVER == {}
