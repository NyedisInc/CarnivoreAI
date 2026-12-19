
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from src.core import db_steps, session_store
from src.core.attention.evidence import AttentionVerdict, STATE_BUSY, STATE_DONE_IDLE
from src.core.attention.ledger import AttentionLedger, Transition
from src.core.attention.watcher import AttentionWatcher, WatchTarget
from src.core.db_models import CURRENT_SCHEMA_VERSION
from src.core.session_notification_policy import NotificationPolicyStore
from src.core.sessions import ghost_mode
from src.core.sessions.ghost_mode_ddl import apply_v115


def _migrated_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db_steps.run_chain(conn, 0, CURRENT_SCHEMA_VERSION)
    return conn


def _insert_session(conn: sqlite3.Connection, uuid: str, tmux_name: str, epoch: int = 1000) -> None:
    conn.execute(
        "INSERT INTO sessions (session_uuid, tmux_name, tmux_created_epoch, origin, created_at, updated_at) "
        "VALUES (?, ?, ?, 'created', '2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z')",
        (uuid, tmux_name, epoch),
    )
    conn.commit()


def test_v115_migration_adds_agent_managed_column_idempotently() -> None:
    conn = _migrated_conn()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    assert "agent_managed" in cols
    assert CURRENT_SCHEMA_VERSION >= 115
    apply_v115(conn)


def test_ghost_mode_preference_defaults_on_and_respects_explicit_false() -> None:
    assert ghost_mode.enabled(None) is True
    assert ghost_mode.enabled(SimpleNamespace(ui_preferences_store=SimpleNamespace(read=lambda: {"values": {}}))) is True
    assert ghost_mode.enabled(SimpleNamespace(ui_preferences_store=SimpleNamespace(read=lambda: {"values": {"mute_agent_spawned_sessions": True}}))) is True
    assert ghost_mode.enabled(SimpleNamespace(ui_preferences_store=SimpleNamespace(read=lambda: {"values": {"mute_agent_spawned_sessions": False}}))) is False


def test_policy_store_and_explicit_unmute_takeover() -> None:
    conn = _migrated_conn()
    _insert_session(conn, "uuid-ghost", "carnivore_ghost", 2000)

    committed = session_store.set_notification_mute(conn, "uuid-ghost", muted=True, agent_managed=True)
    assert committed["muted"] is True
    assert committed["agent_managed"] is True
    assert committed["changed"] is True

    store = NotificationPolicyStore()
    store.hydrate(session_store.notification_policy_rows(conn))
    verdict = store.for_instance("carnivore_ghost", 2000)
    assert verdict.muted is True
    assert verdict.suppresses is True
    assert verdict.agent_managed is True

    taken = session_store.set_notification_mute(conn, "uuid-ghost", muted=False)
    assert taken["muted"] is False
    assert taken["agent_managed"] is False
    assert taken["changed"] is True

    store.apply("uuid-ghost", muted=taken["muted"], generation=taken["generation"], agent_managed=taken["agent_managed"])
    after = store.for_instance("carnivore_ghost", 2000)
    assert after.muted is False
    assert after.suppresses is False
    assert after.agent_managed is False


def test_is_real_owner_input_filters_terminal_focus_and_query_replies() -> None:
    assert ghost_mode.is_real_owner_input("") is False
    assert ghost_mode.is_real_owner_input("\x1b[I") is False
    assert ghost_mode.is_real_owner_input("\x1b[O") is False
    assert ghost_mode.is_real_owner_input("\x1b[<0;12;34M") is False
    assert ghost_mode.is_real_owner_input("\x1b[?1;2c") is False
    assert ghost_mode.is_real_owner_input("\x1b]11;rgb:0000/0000/0000\x07") is False
    assert ghost_mode.is_real_owner_input("\x1b[Ia") is True
    assert ghost_mode.is_real_owner_input("continue\r") is True
    assert ghost_mode.is_real_owner_input("\x03") is True


def test_attention_watcher_skips_unread_and_toast_for_ghost_but_keeps_unread_for_manual_mute() -> None:
    unread_calls: list[str] = []
    toast_calls: list[str] = []

    store = NotificationPolicyStore()
    store.hydrate([
        {"session_uuid": "u-ghost", "tmux_name": "carnivore_g", "tmux_created_epoch": 1, "muted": True, "agent_managed": True, "generation": 1},
        {"session_uuid": "u-muted", "tmux_name": "carnivore_m", "tmux_created_epoch": 2, "muted": True, "agent_managed": False, "generation": 1},
    ])

    by_sid = {
        "ses_g": ("carnivore_g", 1),
        "ses_m": ("carnivore_m", 2),
    }

    watcher = AttentionWatcher(
        list_targets=lambda: [],
        read_evidence=lambda _t, _now: None,
        raise_toast=lambda t, _tr, _k: toast_calls.append(t.session_id),
        set_unread=lambda t: unread_calls.append(t.session_id),
        on_busy_edge=lambda _t, _tr: None,
        ledger=AttentionLedger(),
        read_policy=lambda t: (True, store.for_instance(*by_sid[t.session_id])),
        tick_seconds=0.0,
    )

    tr = Transition(
        key="carnivore_g:1",
        state=STATE_DONE_IDLE,
        previous_state=STATE_BUSY,
        reason="turn_done",
        verdict=AttentionVerdict(state=STATE_DONE_IDLE, reason="turn_done", tier=1),
        at=datetime.now(timezone.utc),
    )

    ghost_target = WatchTarget(session_id="ses_g", key="carnivore_g:1")
    muted_target = WatchTarget(session_id="ses_m", key="carnivore_m:2")

    watcher._act(ghost_target, tr)
    watcher._act(muted_target, tr)

    assert "ses_g" not in unread_calls
    assert "ses_g" not in toast_calls
    assert "ses_m" in unread_calls
    assert "ses_m" not in toast_calls


def test_persist_creation_reuse_rebinds_ghost_policy_to_new_epoch(tmp_path) -> None:
    from src.core.session_manager import SessionManager
    from src.core.tmux_backend import TmuxListing

    db_path = tmp_path / "carnivore.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    db_steps.run_chain(conn, 0, CURRENT_SCHEMA_VERSION)
    _insert_session(conn, "uuid-ghost-wake", "carnivore_old", 1000)
    row_id = conn.execute("SELECT id FROM sessions WHERE session_uuid = ?", ("uuid-ghost-wake",)).fetchone()[0]
    session_store.set_notification_mute(conn, "uuid-ghost-wake", muted=True, agent_managed=True)
    conn.execute("UPDATE sessions SET lifecycle = 'stopped' WHERE id = ?", (row_id,))
    conn.commit()

    store = NotificationPolicyStore()
    store.hydrate(session_store.notification_policy_rows(conn))
    conn.close()

    assert store.for_instance("carnivore_new", 2000).agent_managed is False

    mgr = SessionManager.__new__(SessionManager)
    mgr._notification_policy_store = store
    mgr._writable_datastore_connection = lambda: _open_rw(db_path)  # type: ignore[method-assign]
    mgr._probe_instances = lambda: (  # type: ignore[method-assign]
        "cloude",
        TmuxListing(
            ok=True,
            sessions=[{"name": "carnivore_new", "created_at_epoch": 2000, "tmux_session_id": "$9", "cwd": str(tmp_path)}],
        ),
    )

    result = mgr.persist_creation(
        "carnivore_new",
        working_dir=str(tmp_path),
        reuse_session_id=row_id,
    )
    assert result.recorded is True
    assert result.session_uuid == "uuid-ghost-wake"
    assert result.epoch == 2000

    verdict = store.for_instance("carnivore_new", 2000)
    assert verdict.session_uuid == "uuid-ghost-wake"
    assert verdict.muted is True
    assert verdict.suppresses is True
    assert verdict.agent_managed is True


def test_bind_notification_policy_instance_syncs_out_of_band_db_ghost_flag() -> None:
    from src.core.session_manager import SessionManager

    conn = _migrated_conn()
    _insert_session(conn, "uuid-backfilled", "carnivore_bf", 3000)
    store = NotificationPolicyStore()
    store.hydrate(session_store.notification_policy_rows(conn))
    assert store.for_instance("carnivore_bf", 3000).agent_managed is False

    conn.execute(
        "UPDATE sessions SET agent_managed = 1, notifications_muted = 1, notification_policy_generation = 2 "
        "WHERE session_uuid = ?",
        ("uuid-backfilled",),
    )
    conn.commit()

    mgr = SessionManager.__new__(SessionManager)
    mgr._notification_policy_store = store
    mgr._bind_notification_policy_instance(
        conn,
        "uuid-backfilled",
        tmux_name="carnivore_bf_2",
        tmux_created_epoch=4000,
    )

    verdict = store.for_instance("carnivore_bf_2", 4000)
    assert verdict.session_uuid == "uuid-backfilled"
    assert verdict.muted is True
    assert verdict.agent_managed is True
    assert verdict.generation == 2


def _open_rw(db_path) -> sqlite3.Connection:
    c = sqlite3.connect(str(db_path))
    c.row_factory = sqlite3.Row
    return c
