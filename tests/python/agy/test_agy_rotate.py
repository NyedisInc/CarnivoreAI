
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from src.config.provider_account_switch import ProviderAccountSwitchConfig
from src.config.provider_accounts import ProviderAccount
from src.core.account_switch import agy_rotate
from src.core.account_switch.rotate_state import RotationState
from src.models.provider_ledger import AccountUsage, LedgerSnapshot, LedgerTotal, LoopStatus, UsageWindow

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)


def row(account_id, short=10.0, week=10.0, state="ok"):
    windows = [UsageWindow(kind="gemini-5h", label="5h", used_pct=short, window_seconds=18000, resets_at=NOW + timedelta(hours=2)),
               UsageWindow(kind="gemini-weekly", label="7d", used_pct=week, window_seconds=604800, resets_at=NOW + timedelta(days=3))]
    return AccountUsage(id=account_id, name=account_id, provider="antigravity", credential_state=state, windows=windows)


def info(name, status="idle"):
    return SimpleNamespace(tmux_session=name, activity_status=status, activity_hint=None, session=SimpleNamespace(id="ses_" + name))


class FakeManager:
    def __init__(self):
        self.respawned = []

    async def list_session_infos(self):
        return []

    async def respawn_session(self, name, **kwargs):
        self.respawned.append((name, kwargs))
        return {"ok": True, "kind": "agent"}


def test_pick_target_takes_the_best_other_account_with_a_copy():
    rows = [row("a", short=100), row("b", short=30), row("c", short=10)]
    assert agy_rotate.pick_target(rows, capped_id="a", threshold=99, now=NOW, has_copy=lambda i: True) in ("b", "c")
    assert agy_rotate.pick_target(rows, capped_id="a", threshold=99, now=NOW, has_copy=lambda i: i == "b") == "b"
    assert agy_rotate.pick_target(rows, capped_id="a", threshold=99, now=NOW, has_copy=lambda i: False) is None
    assert agy_rotate.pick_target([row("a"), row("b", state="missing")], capped_id="a", threshold=99, now=NOW) is None


def run_rotate(monkeypatch, tmp_path, sessions, rows, *, copy_ok=True):
    manager = FakeManager()
    swaps = []
    monkeypatch.setattr(agy_rotate, "_STATE", RotationState(path=tmp_path / "rot.json", clock=lambda: NOW.timestamp()))
    monkeypatch.setattr(agy_rotate, "live_agy_sessions", lambda *a, **k: sessions)
    monkeypatch.setattr(agy_rotate.agy_accounts, "has_copy", lambda i: copy_ok)
    monkeypatch.setattr(agy_rotate, "activate_account", lambda path, target, state_dir=None: swaps.append(target))
    monkeypatch.setattr(agy_rotate.auto_switch, "record_switch", lambda *a, **k: {})

    class FakeRotation:
        def __init__(self, *a, **k):
            pass

        async def wait_ready(self, session_id):
            return False

    monkeypatch.setattr(agy_rotate.limit_rotate, "Rotation", FakeRotation)
    snapshot = LedgerSnapshot(accounts=rows, total=LedgerTotal(accounts=len(rows)), loop=LoopStatus(alive=True, last_pass_at=NOW))
    accounts = [ProviderAccount(id=r.id, name=r.id, provider="antigravity") for r in rows]
    switch = ProviderAccountSwitchConfig(auto_switch=True, active_antigravity="a")
    restarted = asyncio.run(agy_rotate.rotate(manager, SimpleNamespace(), snapshot, accounts, switch, config_path=tmp_path / "c.json",
                                              state_dir=tmp_path, now=NOW, parents={}, commands={}))
    return restarted, swaps, manager


EXHAUSTED = {"quota": {"gemini-5h": {"remaining_fraction": 0}}}


def test_limit_swaps_then_restarts_the_limited_and_the_idle_but_not_the_working(monkeypatch, tmp_path):
    sessions = [(info("limited", "unknown"), EXHAUSTED), (info("idle"), {"quota": {}}), (info("busy", "working"), {"quota": {}})]
    restarted, swaps, manager = run_rotate(monkeypatch, tmp_path, sessions, [row("a", short=100), row("b")])
    assert swaps == ["b"] and sorted(restarted) == ["idle", "limited"]
    assert all(kw["live_restart_confirmed"] and kw["require_agent_resume"] for _, kw in manager.respawned)


def test_no_exhausted_quota_means_nothing_happens(monkeypatch, tmp_path):
    restarted, swaps, manager = run_rotate(monkeypatch, tmp_path, [(info("idle"), {"quota": {"gemini-5h": {"remaining_fraction": 0.4}}})], [row("a"), row("b")])
    assert restarted == [] and swaps == [] and manager.respawned == []


def test_no_account_with_headroom_leaves_everything_alone(monkeypatch, tmp_path):
    restarted, swaps, manager = run_rotate(monkeypatch, tmp_path, [(info("limited", "unknown"), EXHAUSTED)], [row("a", short=100)])
    assert restarted == [] and swaps == [] and manager.respawned == []


def test_a_second_pass_in_the_same_block_is_bounded_by_the_attempt_cap(monkeypatch, tmp_path):
    sessions = [(info("limited", "unknown"), EXHAUSTED)]
    first = run_rotate(monkeypatch, tmp_path, sessions, [row("a", short=100), row("b")])
    assert first[1] == ["b"]
    second = run_rotate(monkeypatch, tmp_path, sessions, [row("a", short=100), row("b")])
    assert second[1] == []


def test_persisted_account_snapshot_survives_pid_prune_and_restart(tmp_path):
    from src.core.agy import ledger as agy_ledger, state as agy_state

    folder = agy_state.state_folder(tmp_path)
    folder.mkdir(parents=True)
    pid_file = folder / "4242.json"
    import time

    pid_file.write_text(
        f'{"{"}"email": "second@example.com", "plan_tier": "Ultra", "written_at": {int(time.time())},'
        ' "quota": {"gemini-5h": {"remaining_fraction": 0.9, "reset_in_seconds": 18000}}}'
    )
    found = agy_ledger.newest_state(tmp_path, "agy-second-example-com")
    assert found is not None and found["email"] == "second@example.com"
    assert agy_state.prune(tmp_path, live_pids=set()) == 1
    assert not pid_file.exists()
    survived = agy_ledger.reading_for(tmp_path, "agy-second-example-com", copy_exists=True)
    assert survived["credential_state"] == "ok" and len(survived["windows"]) == 1
    assert survived["windows"][0].used_pct == 10.0


def test_pick_target_falls_back_to_unmeasured_ok_account_with_copy():
    unmeasured = AccountUsage(id="b", name="b", provider="antigravity", credential_state="ok", windows=[])
    assert agy_rotate.pick_target([row("a", short=100), unmeasured], capped_id="a", threshold=99, now=NOW, has_copy=lambda i: True) == "b"
    assert agy_rotate.pick_target([row("a", short=100), unmeasured], capped_id="a", threshold=99, now=NOW, has_copy=lambda i: False) is None


def test_continue_sent_only_to_limited_panes_and_owed_retry_delivers_next_pass(monkeypatch, tmp_path):
    limited = SimpleNamespace(
        tmux_session="limited", activity_status="unknown", activity_hint=None, startup_gate="ready",
        session=SimpleNamespace(id="ses_limited", tmux_created_epoch=10),
    )
    idle = SimpleNamespace(
        tmux_session="idle", activity_status="idle", activity_hint=None, startup_gate="ready",
        session=SimpleNamespace(id="ses_idle", tmux_created_epoch=20),
    )
    pasted = []
    ready_now = {"val": False}

    class ManagerWithGet(FakeManager):
        async def get_session_info(self, sid):
            return limited if sid == "ses_limited" else idle if sid == "ses_idle" else None

    class TrackingRotation:
        def __init__(self, *a, **k):
            pass

        async def session_uuid(self, inf):
            return "uuid-" + inf.tmux_session

        async def wait_ready(self, sid):
            return ready_now["val"]

        async def ready_to_continue(self, inf):
            return ready_now["val"]

        async def paste_continue(self, inf, uuid):
            pasted.append((inf.tmux_session, uuid))

    rot_state = RotationState(path=tmp_path / "rot.json", clock=lambda: NOW.timestamp())
    manager = ManagerWithGet()
    monkeypatch.setattr(agy_rotate, "_STATE", rot_state)
    monkeypatch.setattr(agy_rotate, "live_agy_sessions", lambda *a, **k: [(limited, EXHAUSTED), (idle, {"quota": {}})])
    monkeypatch.setattr(agy_rotate.agy_accounts, "has_copy", lambda i: True)
    monkeypatch.setattr(agy_rotate, "activate_account", lambda *a, **k: None)
    monkeypatch.setattr(agy_rotate.auto_switch, "record_switch", lambda *a, **k: {})
    monkeypatch.setattr(agy_rotate.limit_rotate, "Rotation", TrackingRotation)

    rows = [row("a", short=100), row("b")]
    snapshot = LedgerSnapshot(accounts=rows, total=LedgerTotal(accounts=2), loop=LoopStatus(alive=True, last_pass_at=NOW))
    accounts = [ProviderAccount(id=r.id, name=r.id, provider="antigravity") for r in rows]
    switch = ProviderAccountSwitchConfig(auto_switch=True, active_antigravity="a")

    restarted = asyncio.run(agy_rotate.rotate(manager, SimpleNamespace(), snapshot, accounts, switch,
                                              config_path=tmp_path / "c.json", state_dir=tmp_path, now=NOW, parents={}, commands={}))
    assert sorted(restarted) == ["idle", "limited"]
    assert pasted == []

    ready_now["val"] = True
    limited.activity_status = "idle"
    monkeypatch.setattr(agy_rotate, "live_agy_sessions", lambda *a, **k: [(limited, {"quota": {}}), (idle, {"quota": {}})])
    asyncio.run(agy_rotate.rotate(manager, SimpleNamespace(), snapshot, accounts,
                                  ProviderAccountSwitchConfig(auto_switch=True, active_antigravity="b"),
                                  config_path=tmp_path / "c.json", state_dir=tmp_path, now=NOW, parents={}, commands={}))
    assert pasted == [("limited", "uuid-limited")]


def test_quota_exhausted_ignores_unused_3p_bucket_on_gemini_session():
    from src.core.agy.state import quota_exhausted

    state = {
        "model": {"id": "Gemini 4 Neon (High)", "display_name": "Gemini 4 Neon (High)"},
        "quota": {
            "3p-5h": {"disabled": True, "remaining_fraction": 0},
            "gemini-5h": {"remaining_fraction": 0.95},
            "gemini-weekly": {"remaining_fraction": 0.90},
        },
    }
    assert quota_exhausted(state) is False
    state["quota"]["gemini-5h"]["remaining_fraction"] = 0
    assert quota_exhausted(state) is True


def test_threshold_preswitch_swaps_agy_at_99_without_killing_working_pane(monkeypatch, tmp_path):
    sessions = [(info("idle", "idle"), {"quota": {"gemini-5h": {"remaining_fraction": 0.005}}}),
                (info("busy", "working"), {"quota": {"gemini-5h": {"remaining_fraction": 0.005}}})]
    restarted, swaps, _manager = run_rotate(monkeypatch, tmp_path, sessions, [row("a", short=99.5), row("b", short=10)])
    assert swaps == ["b"]
    assert restarted == ["idle"]


def test_rotation_waits_while_any_agy_runs_and_counts_no_attempt(monkeypatch, tmp_path):
    real = agy_rotate.rotate
    monkeypatch.setattr(agy_rotate, "rotate", lambda *a, **k: real(*a, **{**k, "commands": {70: "/x/agy"}}))
    restarted, swaps, manager = run_rotate(monkeypatch, tmp_path, [(info("limited"), EXHAUSTED)], [row("a", short=100), row("b")])
    assert restarted == [] and swaps == [] and manager.respawned == []
    assert agy_rotate._STATE.may_restart("agy:a:%d" % int(NOW.timestamp() // agy_rotate.RECORD_BLOCK_SECONDS))[0]
    assert not (tmp_path / "rot.json").exists()


def test_a_copy_the_keychain_refuses_is_not_a_target(monkeypatch):
    def refuses(_id):
        raise agy_rotate.agy_accounts.AgyAccountError("copy_unreadable")

    assert agy_rotate.pick_target([row("a"), row("b")], capped_id="a", threshold=99, now=NOW, has_copy=refuses) is None
