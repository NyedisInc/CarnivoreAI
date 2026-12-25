
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional

import pytest

from src.config.provider_account_switch import ProviderAccountSwitchConfig
from src.config.provider_accounts import ProviderAccount
from src.core.account_switch import auto_restart, limit_detect
from src.core.account_switch.pane_account import PaneProfile
from src.core.account_switch.rotate_state import RotationState
from src.core.attention.usage_limit import LimitStop
from src.models.provider_ledger import (
    AccountUsage,
    LedgerSnapshot,
    LedgerTotal,
    LoopStatus,
    UsageWindow,
)

NOW = datetime(2026, 12, 22, 19, 45, tzinfo=timezone.utc)
WORK_RESET = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
SIDE_RESET = datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc)

ACCOUNTS = [
    ProviderAccount(id="claude-code-work", name="Work", provider="claude", claude_config_dir="/p/work"),
    ProviderAccount(id="claude-code-side", name="Side", provider="claude", claude_config_dir="/p/side"),
]


def _snapshot(
    work_pct: float = 100.0,
    side_pct: float = 83.0,
    *,
    fetched_at: Optional[datetime] = None,
) -> LedgerSnapshot:
    return LedgerSnapshot(
        accounts=[
            AccountUsage(
                id="claude-code-work",
                name="Work",
                provider="claude",
                credential_state="ok",
                fetched_at=fetched_at,
                windows=[UsageWindow(kind="seven_day", label="7d", used_pct=work_pct, window_seconds=604800, resets_at=WORK_RESET)],
            ),
            AccountUsage(
                id="claude-code-side",
                name="Side",
                provider="claude",
                credential_state="ok",
                fetched_at=fetched_at,
                windows=[UsageWindow(kind="seven_day", label="7d", used_pct=side_pct, window_seconds=604800, resets_at=SIDE_RESET)],
            ),
        ],
        total=LedgerTotal(accounts=2, windows=[]),
        loop=LoopStatus(alive=True),
    )


def _info(name: str, status: str = "idle") -> SimpleNamespace:
    return SimpleNamespace(
        tmux_session=name,
        agent_family="claude",
        activity_status=status,
        activity_hint=None,
        label=None,
        session=SimpleNamespace(id=f"id_{name}", working_dir="/w", tmux_created_epoch=11),
    )


class _StubManager:
    def __init__(self, infos: List[SimpleNamespace]) -> None:
        self._infos = infos
        self.respawned: List[tuple] = []

    def tmux_socket_name(self) -> str:
        return "cloude"

    async def list_session_infos(self) -> List[SimpleNamespace]:
        return list(self._infos)

    def _build_tmux_status_map(self) -> Dict[str, dict]:
        return {}

    async def get_session_info(self, sid: str) -> Optional[SimpleNamespace]:
        return next((i for i in self._infos if i.session.id == sid), None)

    async def respawn_session(self, name: str, **kwargs) -> dict:
        self.respawned.append((name, kwargs.get("account_id")))
        return {"ok": True, "kind": "agent", "conversation": "resumed"}


class _StubRotation:
    def __init__(self) -> None:
        self.continued: List[str] = []
        self.notices: List[tuple] = []

    async def session_uuid(self, info) -> str:
        return f"uuid_{info.tmux_session}"

    async def pin_for(self, session_uuid: str) -> Optional[str]:
        return None

    async def launchable(self, account: Optional[ProviderAccount]) -> bool:
        return account is not None

    async def move_pointer(self, accounts, switch, from_id, to_id, **_kw) -> bool:
        return False

    async def wait_ready(self, session_id: str) -> bool:
        return True

    async def ready_to_continue(self, info) -> bool:
        return True

    async def paste_continue(self, info, session_uuid) -> None:
        self.continued.append(info.tmux_session)

    def notify(self, outcome: str, **kwargs) -> None:
        self.notices.append((outcome, kwargs))


class _StubEvidence:
    def __init__(
        self,
        stops: Dict[str, LimitStop],
        started_at: Dict[str, Optional[datetime]],
        quiet: float = 300.0,
    ) -> None:
        self._stops = stops
        self._started_at = started_at
        self._quiet = quiet

    async def limit_stop(self, info, *, row=None, force: bool = False) -> Optional[LimitStop]:
        return self._stops.get(info.tmux_session)

    async def body_started_at(self, info) -> Optional[datetime]:
        return self._started_at.get(info.tmux_session)

    async def body_pid(self, info) -> Optional[int]:
        return 4242

    async def resumable(self, name: str) -> bool:
        return True

    async def quiet_seconds(self, name: str) -> float:
        return self._quiet


@pytest.mark.asyncio
async def test_restarted_pane_does_not_poison_new_account_in_caps(tmp_path: Path):
    state = RotationState(path=tmp_path / "limit_rotation.json", clock=lambda: NOW.timestamp())
    state.take_baseline({})

    stop_a = LimitStop(uuid="rec-old-work", timestamp=NOW - timedelta(minutes=10), resets_at=WORK_RESET, rate_limit_type="seven_day")
    stop_b = LimitStop(uuid="rec-stuck-work", timestamp=NOW - timedelta(minutes=5), resets_at=WORK_RESET, rate_limit_type="seven_day")

    infos = [_info("pane_restarted", status="idle"), _info("pane_stuck", status="unknown")]
    mgr = _StubManager(infos)
    rot = _StubRotation()
    ev = _StubEvidence(
        stops={"pane_restarted": stop_a, "pane_stuck": stop_b},
        started_at={"pane_restarted": NOW - timedelta(minutes=8), "pane_stuck": NOW - timedelta(hours=3)},
    )

    profiles = {
        "pane_restarted": "/p/side",
        "pane_stuck": "/p/work",
    }

    async def read_profile(_sock: str, name: str, _var: str) -> PaneProfile:
        return PaneProfile(readable=True, value=profiles[name])

    orig_respawn = mgr.respawn_session

    async def respawn_and_move(name: str, **kwargs) -> dict:
        res = await orig_respawn(name, **kwargs)
        profiles[name] = "/p/side"
        return res

    mgr.respawn_session = respawn_and_move  # type: ignore[method-assign]

    switch = ProviderAccountSwitchConfig(auto_switch=True, threshold_percent=99, active_claude="claude-code-side")
    restarts = await auto_restart.restart_blocked_sessions(
        mgr,
        _snapshot(),
        ACCOUNTS,
        switch,
        now=NOW,
        evidence=ev,
        read_profile=read_profile,
        current_switch=lambda: switch,
        rotation=rot,
        state=state,
    )

    assert "claude-code-side" not in state.capped_accounts()
    assert "claude-code-work" in state.capped_accounts()
    assert len(restarts) == 1
    assert restarts[0].tmux_session == "pane_stuck"
    assert restarts[0].to_account_id == "claude-code-side"
    assert restarts[0].ok is True


@pytest.mark.asyncio
async def test_mismatched_poisoned_cap_is_cleared_against_live_ledger(tmp_path: Path):
    state = RotationState(path=tmp_path / "limit_rotation.json", clock=lambda: NOW.timestamp())
    state.take_baseline({})
    state.note_cap("claude-code-work", WORK_RESET.timestamp())
    state.note_cap("claude-code-side", WORK_RESET.timestamp())
    assert state.capped_accounts() == {"claude-code-work", "claude-code-side"}

    stop = LimitStop(uuid="rec-work-2", timestamp=NOW - timedelta(minutes=5), resets_at=WORK_RESET, rate_limit_type="seven_day")
    infos = [_info("pane_stuck", status="unknown")]
    mgr = _StubManager(infos)
    rot = _StubRotation()
    ev = _StubEvidence(stops={"pane_stuck": stop}, started_at={"pane_stuck": NOW - timedelta(hours=2)})

    profiles = {"pane_stuck": "/p/work"}

    async def read_profile(_sock: str, name: str, _var: str) -> PaneProfile:
        return PaneProfile(readable=True, value=profiles[name])

    orig_respawn = mgr.respawn_session

    async def respawn_and_move(name: str, **kwargs) -> dict:
        res = await orig_respawn(name, **kwargs)
        profiles[name] = "/p/side"
        return res

    mgr.respawn_session = respawn_and_move  # type: ignore[method-assign]

    switch = ProviderAccountSwitchConfig(auto_switch=True, threshold_percent=99, active_claude="claude-code-side")
    restarts = await auto_restart.restart_blocked_sessions(
        mgr,
        _snapshot(work_pct=100.0, side_pct=83.0),
        ACCOUNTS,
        switch,
        now=NOW,
        evidence=ev,
        read_profile=read_profile,
        current_switch=lambda: switch,
        rotation=rot,
        state=state,
    )

    assert "claude-code-side" not in state.capped_accounts()
    assert "claude-code-work" in state.capped_accounts()
    assert len(restarts) == 1
    assert restarts[0].to_account_id == "claude-code-side"
    assert restarts[0].ok is True


def test_real_matching_cap_on_own_window_is_preserved(tmp_path: Path):
    state = RotationState(path=tmp_path / "limit_rotation.json", clock=lambda: NOW.timestamp())
    state.note_cap("claude-code-side", SIDE_RESET.timestamp())
    snap = _snapshot(work_pct=100.0, side_pct=96.0, fetched_at=NOW)
    auto_restart._reconcile_mismatched_caps(state, snap.accounts, threshold=99.0, now=NOW)
    assert "claude-code-side" in state.capped_accounts()


@pytest.mark.asyncio
async def test_lifted_cap_same_reset_cycle_clears_legacy_float_and_rotates(tmp_path: Path):
    import json

    state_file = tmp_path / "limit_rotation.json"
    state_file.write_text(
        json.dumps(
            {
                "_baseline": {"at": NOW.timestamp() - 3600, "done": True, "records": []},
                "_caps": {
                    "claude-code-work": WORK_RESET.timestamp(),
                    "claude-code-side": SIDE_RESET.timestamp(),
                },
            }
        )
    )
    state = RotationState(path=state_file, clock=lambda: NOW.timestamp())
    assert state.capped_accounts() == {"claude-code-work", "claude-code-side"}

    stop = LimitStop(
        uuid="rec-work-3691",
        timestamp=NOW - timedelta(minutes=10),
        resets_at=WORK_RESET,
        rate_limit_type="seven_day",
    )
    infos = [_info("pane_stuck", status="unknown")]
    mgr = _StubManager(infos)
    rot = _StubRotation()
    ev = _StubEvidence(stops={"pane_stuck": stop}, started_at={"pane_stuck": NOW - timedelta(hours=2)})
    profiles = {"pane_stuck": "/p/work"}

    async def read_profile(_sock: str, name: str, _var: str) -> PaneProfile:
        return PaneProfile(readable=True, value=profiles[name])

    orig_respawn = mgr.respawn_session

    async def respawn_and_move(name: str, **kwargs) -> dict:
        res = await orig_respawn(name, **kwargs)
        profiles[name] = "/p/side"
        return res

    mgr.respawn_session = respawn_and_move  # type: ignore[method-assign]

    switch = ProviderAccountSwitchConfig(auto_switch=True, threshold_percent=99, active_claude="claude-code-side")
    restarts = await auto_restart.restart_blocked_sessions(
        mgr,
        _snapshot(work_pct=100.0, side_pct=4.0, fetched_at=NOW - timedelta(seconds=30)),
        ACCOUNTS,
        switch,
        now=NOW,
        evidence=ev,
        read_profile=read_profile,
        current_switch=lambda: switch,
        rotation=rot,
        state=state,
    )

    assert "claude-code-side" not in state.capped_accounts()
    assert "claude-code-work" in state.capped_accounts()
    assert len(restarts) == 1
    assert restarts[0].to_account_id == "claude-code-side"
    assert restarts[0].ok is True


def test_lifted_cap_dict_requires_fresh_ledger_after_noted_at(tmp_path: Path):
    noted_at = NOW - timedelta(minutes=2)
    state = RotationState(path=tmp_path / "limit_rotation.json", clock=lambda: NOW.timestamp())
    state.note_cap(
        "claude-code-side",
        SIDE_RESET.timestamp(),
        kind="seven_day",
        observed_at=noted_at.timestamp(),
    )

    lagging_snap = _snapshot(work_pct=100.0, side_pct=4.0, fetched_at=NOW)
    auto_restart._reconcile_mismatched_caps(state, lagging_snap.accounts, threshold=99.0, now=NOW)
    assert "claude-code-side" in state.capped_accounts()

    later = noted_at + timedelta(minutes=6)
    fresh_snap = _snapshot(work_pct=100.0, side_pct=4.0, fetched_at=later)
    auto_restart._reconcile_mismatched_caps(state, fresh_snap.accounts, threshold=99.0, now=later)
    assert "claude-code-side" not in state.capped_accounts()


def test_lifted_cap_preserves_model_specific_kind_not_present_in_ledger(tmp_path: Path):
    noted_at = NOW - timedelta(hours=12)
    state = RotationState(path=tmp_path / "limit_rotation.json", clock=lambda: NOW.timestamp())
    state.note_cap(
        "claude-code-side",
        SIDE_RESET.timestamp(),
        kind="seven_day_sonnet",
        observed_at=noted_at.timestamp(),
    )
    snap = _snapshot(work_pct=100.0, side_pct=4.0, fetched_at=NOW)
    auto_restart._reconcile_mismatched_caps(state, snap.accounts, threshold=99.0, now=NOW)
    assert "claude-code-side" in state.capped_accounts()


@pytest.mark.asyncio
async def test_historical_lifted_stop_on_side_does_not_repoison_caps_in_same_pass(tmp_path: Path):
    state = RotationState(path=tmp_path / "limit_rotation.json", clock=lambda: NOW.timestamp())
    state.take_baseline({})

    old_side_stop = LimitStop(
        uuid="rec-old-side-lifted",
        timestamp=NOW - timedelta(hours=12),
        resets_at=SIDE_RESET,
        rate_limit_type="seven_day",
    )
    work_stop = LimitStop(
        uuid="rec-work-now",
        timestamp=NOW - timedelta(minutes=10),
        resets_at=WORK_RESET,
        rate_limit_type="seven_day",
    )

    infos = [_info("pane_old_side", status="unknown"), _info("pane_stuck_work", status="unknown")]
    mgr = _StubManager(infos)
    rot = _StubRotation()

    async def pin_for(session_uuid: str) -> Optional[str]:
        return "claude-code-side" if session_uuid == "uuid_pane_old_side" else None

    rot.pin_for = pin_for  # type: ignore[method-assign]
    ev = _StubEvidence(
        stops={"pane_old_side": old_side_stop, "pane_stuck_work": work_stop},
        started_at={"pane_old_side": NOW - timedelta(days=2), "pane_stuck_work": NOW - timedelta(hours=2)},
    )
    profiles = {"pane_old_side": "/p/side", "pane_stuck_work": "/p/work"}

    async def read_profile(_sock: str, name: str, _var: str) -> PaneProfile:
        return PaneProfile(readable=True, value=profiles[name])

    orig_respawn = mgr.respawn_session

    async def respawn_and_move(name: str, **kwargs) -> dict:
        res = await orig_respawn(name, **kwargs)
        profiles[name] = "/p/side"
        return res

    mgr.respawn_session = respawn_and_move  # type: ignore[method-assign]

    switch = ProviderAccountSwitchConfig(auto_switch=True, threshold_percent=99, active_claude="claude-code-side")
    restarts = await auto_restart.restart_blocked_sessions(
        mgr,
        _snapshot(work_pct=100.0, side_pct=4.0, fetched_at=NOW - timedelta(seconds=30)),
        ACCOUNTS,
        switch,
        now=NOW,
        evidence=ev,
        read_profile=read_profile,
        current_switch=lambda: switch,
        rotation=rot,
        state=state,
    )

    assert "claude-code-side" not in state.capped_accounts()
    assert len(restarts) == 1
    assert restarts[0].tmux_session == "pane_stuck_work"
    assert restarts[0].to_account_id == "claude-code-side"
    assert restarts[0].ok is True


def test_pane_stop_preserves_first_seen_timestamp_across_passes(monkeypatch):
    auto_restart._PANE_STOP_FIRST_SEEN.clear()
    t0 = NOW - timedelta(seconds=180)
    t1 = NOW
    screen = "────────────────────────────────────────\n  ⚠ Usage limit reached · limit resets 8pm\n"

    manager = SimpleNamespace(tmux_socket_name=lambda: "cloude", claude_uuid_for_tmux_name=lambda _n: "conv-pane-1")
    monkeypatch.setattr(auto_restart, "capture_screen", lambda _s, _n: screen)

    ev1 = auto_restart.SessionEvidence(manager)
    async def no_tx(_info):
        return None
    ev1._transcript_stop = no_tx  # type: ignore[method-assign]
    info = SimpleNamespace(tmux_session="carnivore_app-16", agent_family="claude")

    class _Clock:
        current = t0
        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(auto_restart, "datetime", _Clock)
    stop1 = asyncio.run(ev1.limit_stop(info, force=True))
    assert stop1 is not None and limit_detect.is_pane_stop(stop1)
    assert stop1.timestamp == t0

    _Clock.current = t1
    ev2 = auto_restart.SessionEvidence(manager)
    ev2._transcript_stop = no_tx  # type: ignore[method-assign]
    stop2 = asyncio.run(ev2.limit_stop(info, force=True))
    assert stop2 is not None and stop2.uuid == stop1.uuid
    assert stop2.timestamp == t0
    assert (t1 - stop2.timestamp).total_seconds() == 180.0
