
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from src.core import session_store
from src.core.attention.evidence import (
    AttentionVerdict, REASON_INPUT, STATE_BUSY, STATE_DONE_IDLE, STATE_NEEDS_USER,
)
from src.core.attention.ledger import AttentionLedger, Transition
from src.core.attention.watcher import AttentionWatcher, WatchTarget
from src.core.session_notification_policy import NotificationPolicyStore
from src.core.sessions import ghost_mode
from src.main import app
from tests.python.mcp.test_mcp_write import _call, _fake_create, _text, env  # noqa: F401

OFF = {"mute_agent_spawned_sessions": False}
HELPERS = {"mute_agent_spawned_sessions": False, "quiet_agent_helpers_only": True}
ALL_ABSENT: dict = {}
ALL_TRUE = {"mute_agent_spawned_sessions": True}


def _state(values: dict) -> SimpleNamespace:
    return SimpleNamespace(ui_preferences_store=SimpleNamespace(read=lambda: {"values": values}))


@pytest.mark.parametrize("values,expected", [
    (ALL_ABSENT, "all"), (ALL_TRUE, "all"), (OFF, "off"), (HELPERS, "helpers"),
    ({"quiet_agent_helpers_only": True}, "all"), ({**ALL_TRUE, "quiet_agent_helpers_only": True}, "all"),
    ({"mute_agent_spawned_sessions": False, "quiet_agent_helpers_only": False}, "off"),
])
def test_mode_resolves_the_two_fields_in_one_place(values, expected):
    assert ghost_mode.mode(_state(values)) == expected
    assert ghost_mode.mode(None) == "all"


@pytest.fixture
def writes(monkeypatch, tmp_path):
    stamps: list = []
    db = tmp_path / "ghost-stamp-stub.db"
    monkeypatch.setattr(ghost_mode, "_open_db", lambda _state: sqlite3.connect(db))

    async def uuid_of(_state, *, session_id, session_uuid):
        return session_uuid or f"u-{session_id}"

    def record(_conn, _uuid, *, muted, agent_managed=None, **_):
        stamps.append((muted, agent_managed))
        return {"muted": muted, "agent_managed": agent_managed, "generation": 1, "changed": True}

    monkeypatch.setattr(ghost_mode, "_resolve_uuid", uuid_of)
    monkeypatch.setattr(ghost_mode, "_apply_policy_in_memory", lambda *a, **k: None)
    monkeypatch.setattr(session_store, "set_notification_mute", record)
    return stamps


@pytest.mark.parametrize("values,helper,expected", [
    (OFF, True, []), (OFF, False, []),
    (ALL_ABSENT, True, [(True, True)]), (ALL_ABSENT, False, [(True, True)]),
    (HELPERS, True, [(False, True)]),
    (HELPERS, False, []),
])
def test_mark_ghost_stamp_per_mode(writes, values, helper, expected):
    stamped = asyncio.run(ghost_mode.mark_ghost(_state(values), session_id="ses_1", helper=helper))
    assert writes == expected and stamped is bool(expected)


@pytest.mark.parametrize("values,arg,expected", [
    (OFF, None, []), (OFF, True, []),
    (ALL_ABSENT, None, [(True, True)]), (ALL_TRUE, True, [(True, True)]),
    (HELPERS, None, []), (HELPERS, False, []), (HELPERS, True, [(False, True)]),
])
def test_session_create_stamps_by_mode_and_helper_argument(env, monkeypatch, tmp_path, writes, values, arg, expected):  # noqa: F811
    client, mgr, _, _ = env
    monkeypatch.setattr(app.state, "ui_preferences_store", _state(values).ui_preferences_store, raising=False)
    made = _fake_create(monkeypatch, mgr)
    args = {"working_dir": str(tmp_path), "name": "h", **({} if arg is None else {"helper": arg})}
    reply = _call(client, mgr, "session_create", args)
    held = json.loads(_text(reply)) if not reply.get("isError") else pytest.fail(_text(reply))
    assert client.post(f"/api/v1/agent-actions/{held['id']}/approve").status_code == 200
    assert len(made) == 1 and writes == expected


def test_session_create_refuses_a_non_boolean_helper(env, tmp_path):  # noqa: F811
    client, mgr, _, _ = env
    result = _call(client, mgr, "session_create", {"working_dir": str(tmp_path), "helper": "yes"})
    assert result["isError"] is True and "helper" in _text(result)


@pytest.mark.parametrize("values,expected", [(OFF, []), (ALL_ABSENT, [(True, True)]), (HELPERS, [])])
def test_a_paired_session_create_is_normal_under_helpers(monkeypatch, writes, values, expected):
    from src.api import session_crud_routes as routes
    from src.models import CreateSessionRequest

    async def fake(_request, _body, **_):
        return SimpleNamespace(id="ses_p")

    monkeypatch.setattr(routes, "create_session_with_extra", fake)
    request = SimpleNamespace(app=SimpleNamespace(state=_state(values)),
                              state=SimpleNamespace(peer_grant=object()))
    body = CreateSessionRequest(working_dir="/tmp", peer_creator_project_uid="a" * 32)
    asyncio.run(routes.create_session(request, body))
    assert writes == expected


@pytest.mark.parametrize("values,expected", [(OFF, []), (ALL_ABSENT, [(True, True)]), (HELPERS, [(False, True)])])
def test_peer_spawn_pane_is_always_a_helper(monkeypatch, writes, values, expected):
    from src.core.crosstalk import directory, peer_create

    async def fake(_request, _body, **_):
        return SimpleNamespace(id="ses_s")

    async def info(session_id=None):
        return SimpleNamespace(tmux_session="carnivore_s", session_row_id=7, session=SimpleNamespace(tmux_created_epoch=1))

    monkeypatch.setattr("src.api.session_crud_routes.create_session_with_extra", fake)
    monkeypatch.setattr(directory, "_session_details", lambda ids: {7: ("u-7",)})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        **vars(_state(values)), session_manager=SimpleNamespace(get_session_info=info))))
    asyncio.run(peer_create.create_pane(request, target_dir="/tmp/x", agent_type="claude", label=None, model=None, extra_args=[]))
    assert writes == expected


def _row(muted: bool, managed: bool) -> dict:
    return {"session_uuid": "u", "tmux_name": "carnivore_h", "tmux_created_epoch": 1, "muted": muted,
            "agent_managed": managed, "generation": 1}


def _transition(state: str, reason: str) -> Transition:
    return Transition(key="carnivore_h:1", state=state, previous_state=STATE_BUSY, reason=reason,
                      verdict=AttentionVerdict(state=state, reason=reason, tier=1), at=datetime.now(timezone.utc))


def _watch(row: dict):
    store = NotificationPolicyStore()
    store.hydrate([row])
    unread: list = []
    toasts: list = []
    watcher = AttentionWatcher(
        list_targets=lambda: [], read_evidence=lambda _t, _n: None,
        raise_toast=lambda _t, kind, _tr: toasts.append(kind), set_unread=lambda t: unread.append(t.session_id),
        on_busy_edge=lambda _t, _tr: None, ledger=AttentionLedger(),
        read_policy=lambda t: (True, store.for_instance("carnivore_h", 1)), tick_seconds=0.0)
    return watcher, unread, toasts


TARGET = WatchTarget(session_id="ses_h", key="carnivore_h:1")


def test_a_quiet_helper_finishing_raises_nothing():
    watcher, unread, toasts = _watch(_row(muted=False, managed=True))
    watcher._act(TARGET, _transition(STATE_DONE_IDLE, "turn_done"))
    assert unread == [] and toasts == []


@pytest.mark.parametrize("reason,kind", [("permission", "PermissionRequest"), ("question", "PermissionRequest"), (REASON_INPUT, "Notification")])
def test_a_quiet_helper_waiting_on_the_owner_raises_like_a_normal_session(reason, kind):
    quiet, _, quiet_toasts = _watch(_row(muted=False, managed=True))
    normal, _, normal_toasts = _watch(_row(muted=False, managed=False))
    silent, _, silent_toasts = _watch(_row(muted=True, managed=True))
    for watcher in (quiet, normal, silent):
        watcher._act(TARGET, _transition(STATE_NEEDS_USER, reason))
    assert quiet_toasts == normal_toasts == [kind]
    assert silent_toasts == []


def test_explicit_unmute_clears_a_quiet_helper_and_a_stamp_survives_apply():
    store = NotificationPolicyStore()
    store.hydrate([])
    store.apply("u", muted=False, generation=1, agent_managed=True)
    assert store.for_uuid("u").agent_managed is True and store.for_uuid("u").suppresses is False
    store.apply("u", muted=False, generation=2)
    assert store.for_uuid("u").agent_managed is False


def test_the_routes_that_always_make_helpers_rely_on_the_default():
    import inspect

    assert inspect.signature(ghost_mode.mark_ghost).parameters["helper"].default is True


def test_an_older_tab_writing_the_boolean_alone_clears_the_helpers_flag():
    from src.core.ui_preferences import block

    config, _, _ = block.apply_changes({}, {"mute_agent_spawned_sessions": False, "quiet_agent_helpers_only": True})
    assert block.read_block(config)["values"]["quiet_agent_helpers_only"] is True
    config, new_block, moved = block.apply_changes(config, {"mute_agent_spawned_sessions": False})
    assert "quiet_agent_helpers_only" not in new_block["values"] and moved == {"quiet_agent_helpers_only": None}
    assert ghost_mode.mode(_state(new_block["values"])) == "off"
    config, _, _ = block.apply_changes(config, {"mute_agent_spawned_sessions": False, "quiet_agent_helpers_only": True})
    config, kept, _ = block.apply_changes(config, {"mute_agent_spawned_sessions": False, "quiet_agent_helpers_only": True})
    assert kept["values"]["quiet_agent_helpers_only"] is True
