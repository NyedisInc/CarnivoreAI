
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from src.config.provider_account_switch import ProviderAccountSwitchConfig
from src.config.provider_accounts import ProviderAccount
from src.core.account_switch import (
    auto_restart,
    auto_switch,
    codex_follow,
    codex_migrate,
    limit_detect,
    limit_rotate,
    pane_account,
    store,
)
from src.core.account_switch.rotate_state import RotationState
from src.core.attention.usage_limit import LimitStop
from src.core.provider_ledger import accounts_store
from src.core.session_resume_target import CONVERSATION_RESUMED
from src.models.provider_ledger import AccountUsage, LedgerSnapshot, LedgerTotal, LoopStatus, UsageWindow

NOW = datetime(2026, 12, 15, 13, 0, tzinfo=timezone.utc)
TID = "00000000-0000-7000-8000-000000000001"


def _codex_usage(account_id: str, pct: float) -> AccountUsage:
    return AccountUsage(
        id=account_id,
        name=account_id,
        provider="codex",
        credential_state="ok",
        windows=[
            UsageWindow(
                kind="primary",
                label="7d",
                used_pct=pct,
                window_seconds=7 * 24 * 3600,
                resets_at=NOW + timedelta(days=5),
            )
        ],
    )


def _snapshot(*rows: AccountUsage) -> LedgerSnapshot:
    return LedgerSnapshot(
        accounts=list(rows),
        total=LedgerTotal(accounts=len(rows)),
        loop=LoopStatus(alive=True, last_pass_at=NOW),
    )


def test_codex_auto_switch_moves_active_codex_pointer_at_threshold(tmp_path):
    home_a = tmp_path / "codex-a"
    home_b = tmp_path / "codex-b"
    home_a.mkdir()
    home_b.mkdir()
    config = tmp_path / "config.json"
    config.write_text("{}")
    accounts_store.upsert_account(config, ProviderAccount(id="cx-a", name="A", provider="codex", codex_home=str(home_a)))
    accounts_store.upsert_account(config, ProviderAccount(id="cx-b", name="B", provider="codex", codex_home=str(home_b)))
    store.set_active(config, "codex", "cx-a")
    store.set_auto(config, enabled=True, threshold_percent=99)

    applied = asyncio.run(
        auto_switch.after_pass(
            _snapshot(_codex_usage("cx-a", 100.0), _codex_usage("cx-b", 0.0)),
            app_state=None,
            config_path=lambda: config,
            clock=lambda: NOW,
        )
    )
    assert len(applied) == 1
    assert (applied[0].provider, applied[0].from_account_id, applied[0].to_account_id) == ("codex", "cx-a", "cx-b")
    assert store.read_switch(config).active_codex == "cx-b"


def test_codex_migrate_rollout_clones_and_archives_source(tmp_path):
    src_home = tmp_path / "src"
    dst_home = tmp_path / "dst"
    src_rollout = src_home / "sessions" / "2026" / "12" / "11" / f"rollout-2026-12-11T23-39-33-{TID}.jsonl"
    src_rollout.parent.mkdir(parents=True)
    dst_home.mkdir()
    payload = '{"type":"event_msg","payload":{"type":"task_complete"}}\n'
    src_rollout.write_text(payload)

    migrated = codex_migrate.migrate_rollout(str(src_home), str(dst_home), TID)
    assert migrated is not None
    expected_dst = dst_home / "sessions" / "2026" / "12" / "11" / src_rollout.name
    assert migrated == expected_dst
    assert expected_dst.read_text() == payload
    assert src_rollout.is_file()

    assert codex_migrate.archive_source_rollout(str(src_home), str(dst_home), TID) is True
    assert not src_rollout.exists()
    archived = src_home / codex_migrate.MIGRATED_ARCHIVE_DIR / "2026" / "12" / "11" / src_rollout.name
    assert archived.read_text() == payload
    assert expected_dst.read_text() == payload


def test_rollout_home_prefers_newest_rollout_when_present_in_two_homes(tmp_path):
    home_a = tmp_path / "home-a"
    home_b = tmp_path / "home-b"
    for h in (home_a, home_b):
        h.mkdir()
        (h / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "synthetic-key"}))
    r_a = home_a / "sessions" / "2026" / "12" / "11" / f"rollout-2026-12-11T00-00-00-{TID}.jsonl"
    r_b = home_b / "sessions" / "2026" / "12" / "11" / f"rollout-2026-12-11T00-00-00-{TID}.jsonl"
    r_a.parent.mkdir(parents=True)
    r_b.parent.mkdir(parents=True)
    r_a.write_text("older\n")
    r_b.write_text("newer-longer-rollout\n")
    os.utime(r_a, (1_700_000_000, 1_700_000_000))
    os.utime(r_b, (1_800_000_000, 1_800_000_000))

    config = tmp_path / "config.json"
    config.write_text("{}")
    accounts_store.upsert_account(config, ProviderAccount(id="cx-a", name="A", provider="codex", codex_home=str(home_a)))
    accounts_store.upsert_account(config, ProviderAccount(id="cx-b", name="B", provider="codex", codex_home=str(home_b)))

    kept = codex_follow.rollout_home(config, TID)
    assert kept is not None and kept.account_id == "cx-b"


def test_codex_limit_detect_rollout_and_pane_banner():
    limit_line = json.dumps({
        "timestamp": "2026-12-15T12:43:21.234Z",
        "type": "event_msg",
        "payload": {
            "type": "task_complete",
            "turn_id": "turn-limit-1",
            "error": {"message": "Your workspace is out of credits.", "codex_error_info": "usage_limit_exceeded"},
        },
    })
    bg_item = json.dumps({
        "timestamp": "2026-12-15T12:48:39.921Z",
        "type": "event_msg",
        "payload": {"type": "item_completed", "turn_id": "turn-old"},
    })
    stop = limit_detect.codex_last_limit_stop([limit_line, bg_item])
    assert stop is not None and stop.uuid == "codex:turn-limit-1" and stop.resets_at is None

    later_user = json.dumps({"timestamp": "2026-12-15T12:50:00Z", "type": "event_msg", "payload": {"type": "user_message"}})
    assert limit_detect.codex_last_limit_stop([limit_line, later_user]) is None

    clean_done = json.dumps({"timestamp": "2026-12-15T12:51:00Z", "type": "event_msg", "payload": {"type": "task_complete", "turn_id": "t2"}})
    assert limit_detect.codex_last_limit_stop([limit_line, clean_done]) is None

    screen = "Standing by.\n■ Usage limit reached. You've reached your usage limit. Increase your limits to continue using codex.\n› Ask Codex to do anything\n"
    assert limit_detect.codex_pane_stop_label(screen) == "codex-limit"
    assert limit_detect.codex_pane_stop_label("All done.\n› Ask Codex to do anything\n") is None


def test_auto_restart_rotates_limit_stopped_codex_session_and_continues(tmp_path):
    home_a = tmp_path / "acct-a"
    home_b = tmp_path / "acct-b"
    home_a.mkdir()
    home_b.mkdir()
    config = tmp_path / "config.json"
    config.write_text("{}")
    acct_a = ProviderAccount(id="acct-a", name="Codex A", provider="codex", codex_home=str(home_a))
    acct_b = ProviderAccount(id="acct-b", name="Codex B", provider="codex", codex_home=str(home_b))
    accounts_store.upsert_account(config, acct_a)
    accounts_store.upsert_account(config, acct_b)
    store.set_auto(config, enabled=True, threshold_percent=99)

    pane_home = {"current": str(home_a)}
    info = SimpleNamespace(
        tmux_session="carnivore_Home-7",
        agent_family="codex",
        activity_status="idle",
        activity_hint="codex_turn_failed",
        startup_gate="ready",
        session=SimpleNamespace(id="ses_game", tmux_created_epoch=100, pty_pid=35128, working_dir=str(tmp_path)),
    )

    class FakeManager:
        def __init__(self):
            self.respawns = []

        def tmux_socket_name(self):
            return "cloude"

        async def list_session_infos(self):
            return [info]

        def _build_tmux_status_map(self):
            return {"carnivore_Home-7": {"window_activity": 1}}

        async def get_session_info(self, session_id):
            return info if session_id == "ses_game" else None

        async def respawn_session(self, name, **kwargs):
            self.respawns.append((name, kwargs))
            if kwargs.get("account_id") == "acct-b":
                pane_home["current"] = str(home_b)
                info.session.pty_pid = 44444
            return {"ok": True, "kind": "agent", "conversation": CONVERSATION_RESUMED}

    class FakeEvidence:
        async def limit_stop(self, row_info, *, row=None, force=False):
            return LimitStop(uuid="codex:turn-1", timestamp=NOW - timedelta(minutes=5), resets_at=None, rate_limit_type=None)

        async def quiet_seconds(self, name):
            return 300.0

        async def body_started_at(self, row_info):
            return None

        async def body_pid(self, row_info):
            return row_info.session.pty_pid

        async def resumable(self, name):
            return True

    class FakeRotation:
        def __init__(self):
            self.moved = []
            self.pasted = []
            self.notices = []

        async def session_uuid(self, row_info):
            return "dur-game-uuid"

        async def pin_for(self, session_uuid):
            return None

        async def launchable(self, account):
            return account is not None and account.provider == "codex"

        async def move_pointer(self, accounts, switch, from_id, to_id, *, provider="claude"):
            self.moved.append((provider, from_id, to_id))
            return await limit_rotate.Rotation(None, lambda: config).move_pointer(
                accounts, switch, from_id, to_id, provider=provider
            )

        async def wait_ready(self, session_id):
            return True

        async def ready_to_continue(self, row_info):
            return True

        async def paste_continue(self, row_info, session_uuid):
            self.pasted.append((row_info.session.id, session_uuid))

        def notify(self, outcome, *, session, from_account_id, to_account_id, limit_kind,
                   moved=False, from_name="", to_name="", provider="claude"):
            self.notices.append((provider, outcome, session, from_account_id, to_account_id, moved))

    async def fake_read_profile(socket, name, variable):
        assert variable == "CODEX_HOME"
        return pane_account.PaneProfile(readable=True, value=pane_home["current"])

    state = RotationState(path=tmp_path / "rot.json", clock=lambda: NOW.timestamp())
    state.take_baseline({})
    manager = FakeManager()
    rotation = FakeRotation()
    switch = store.read_switch(config)
    restarts = asyncio.run(
        auto_restart.restart_blocked_sessions(
            manager,
            _snapshot(_codex_usage("acct-a", 100.0), _codex_usage("acct-b", 0.0)),
            [acct_a, acct_b],
            switch,
            now=NOW,
            evidence=FakeEvidence(),
            read_profile=fake_read_profile,
            current_switch=lambda: store.read_switch(config),
            rotation=rotation,
            state=state,
        )
    )

    assert len(restarts) == 1 and restarts[0].ok is True
    assert (restarts[0].from_account_id, restarts[0].to_account_id) == ("acct-a", "acct-b")
    assert store.read_switch(config).active_codex == "acct-b"
    assert rotation.pasted == [("ses_game", "dur-game-uuid")]
    assert rotation.notices == [("codex", limit_rotate.ROTATED, "carnivore_Home-7", "acct-a", "acct-b", True)]
