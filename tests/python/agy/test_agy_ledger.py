
from __future__ import annotations

import asyncio

import pytest
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.config.provider_account_switch import ProviderAccountSwitchConfig, pointer_field
from src.config.provider_accounts import ProviderAccount, has_profile_dir, profile_dir_for
from src.core.agy import ledger
from src.core.provider_ledger.poller_core import LedgerPoller
from src.models.provider_ledger import AccountUsage

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)


def write_state(folder: Path, pid: int, **fields) -> None:
    (folder / "agy-state").mkdir(parents=True, exist_ok=True)
    (folder / "agy-state" / ("%d.json" % pid)).write_text(json.dumps(fields))


def test_windows_from_state_maps_used_disabled_and_reset():
    state = {"written_at": NOW.timestamp(), "quota": {
        "gemini-5h": {"remaining_fraction": 0.25, "reset_time": (NOW + timedelta(hours=2)).isoformat()},
        "gemini-weekly": {"remaining_fraction": 0.9, "reset_in_seconds": 3600},
        "3p-5h": {"disabled": True},
        "junk": "x",
    }}
    rows = {w.kind: w for w in ledger.windows_from_state(state, NOW)}
    assert rows["gemini-5h"].used_pct == 75.0 and rows["gemini-5h"].label == "5h" and rows["gemini-5h"].window_seconds == 18000
    assert rows["gemini-5h"].resets_at == NOW + timedelta(hours=2)
    assert rows["gemini-weekly"].label == "7d" and rows["gemini-weekly"].used_pct == 10.0
    assert rows["gemini-weekly"].resets_at == NOW + timedelta(hours=1)
    assert rows["3p-5h"].used_pct == 100.0 and rows["3p-5h"].label == "3p 5h" and "junk" not in rows


def test_inactive_3p_epoch_zero_placeholders_are_omitted_and_active_ones_labeled():
    state = {"written_at": NOW.timestamp(), "quota": {
        "3p-5h": {"remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z", "reset_in_seconds": 0},
        "3p-weekly": {"remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z", "reset_in_seconds": 0},
        "gemini-5h": {"remaining_fraction": 0.98, "reset_time": (NOW + timedelta(hours=4)).isoformat()},
        "gemini-weekly": {"remaining_fraction": 0.99, "reset_time": (NOW + timedelta(days=6)).isoformat()},
    }}
    windows = ledger.windows_from_state(state, NOW)
    assert [(w.kind, w.label, w.window_seconds) for w in windows] == [
        ("gemini-5h", "5h", 18000),
        ("gemini-weekly", "7d", 604800),
    ]
    active = {"written_at": NOW.timestamp(), "quota": {
        "3p-weekly": {"remaining_fraction": 0.8, "reset_time": (NOW + timedelta(days=3)).isoformat()},
    }}
    active_rows = ledger.windows_from_state(active, NOW)
    assert [(w.kind, w.label, w.used_pct, w.window_seconds) for w in active_rows] == [("3p-weekly", "3p 7d", 20.0, 604800)]


def test_cached_entries_reuses_unchanged_files_when_one_file_updates(tmp_path, monkeypatch):
    from src.core.agy import state as agy_state

    write_state(tmp_path, 10, email="a@x.com", written_at=10, conversation_id="c1")
    write_state(tmp_path, 11, email="a@x.com", written_at=20, conversation_id="c2")
    folder = agy_state.state_folder(tmp_path)
    assert len(agy_state.cached_entries(folder)) == 2

    opened = []
    real_open = open

    def spy_open(path, *args, **kwargs):
        opened.append(str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", spy_open)
    assert len(agy_state.cached_entries(folder)) == 2
    assert opened == []
    write_state(tmp_path, 11, email="a@x.com", written_at=30, conversation_id="c2", extra="changed")
    assert len(agy_state.cached_entries(folder)) == 2
    assert len(opened) == 1 and opened[0].endswith("11.json")


def test_a_lapsed_window_reads_as_reset():
    state = {"quota": {"gemini-5h": {"remaining_fraction": 0.0, "reset_time": (NOW - timedelta(minutes=1)).isoformat()}}}
    window = ledger.windows_from_state(state, NOW)[0]
    assert window.used_pct == 0.0 and window.resets_at is None


def test_stale_past_reset_time_at_write_time_preserves_live_usage():
    state = {
        "written_at": NOW.timestamp(),
        "quota": {
            "gemini-5h": {
                "remaining_fraction": 0.89777416,
                "reset_in_seconds": 0,
                "reset_time": (NOW - timedelta(days=3)).isoformat(),
            },
        },
    }
    window = ledger.windows_from_state(state, NOW)[0]
    assert window.used_pct == 10.22 and window.resets_at is None and window.window_seconds == 18000
    lapsed = {
        "written_at": (NOW - timedelta(hours=2)).timestamp(),
        "quota": {
            "gemini-5h": {
                "remaining_fraction": 0.25,
                "reset_time": (NOW - timedelta(minutes=1)).isoformat(),
            },
        },
    }
    lapsed_win = ledger.windows_from_state(lapsed, NOW)[0]
    assert lapsed_win.used_pct == 0.0 and lapsed_win.resets_at is None


def test_prune_removes_dead_pid_json_and_orphaned_tmp_files(tmp_path):
    from src.core.agy import state as agy_state

    write_state(tmp_path, 100, email="a@x.com", written_at=10)
    write_state(tmp_path, 200, email="a@x.com", written_at=10)
    folder = agy_state.state_folder(tmp_path)
    (folder / "200.json.9999.tmp").write_text("partial")
    (folder / "100.json.8888.tmp").write_text("active-write")
    removed = agy_state.prune(tmp_path, {100})
    assert removed == 2
    remaining = sorted(p.name for p in folder.iterdir())
    assert remaining == ["100.json", "100.json.8888.tmp", "closed"]


def test_newest_state_matches_the_account_by_its_email_slug(tmp_path):
    write_state(tmp_path, 1, email="a@x.com", written_at=10, plan_tier="pro")
    write_state(tmp_path, 2, email="b@x.com", written_at=20)
    write_state(tmp_path, 3, email="a@x.com", written_at=30, plan_tier="ultra")
    write_state(tmp_path, 4, written_at=99)
    assert ledger.newest_state(tmp_path)["email"] == "a@x.com"
    assert ledger.newest_state(tmp_path, "agy-a-x-com")["plan_tier"] == "ultra"
    assert ledger.newest_state(tmp_path, "agy-nobody") is None
    reading = ledger.reading_for(tmp_path, "agy-b-x-com", True)
    assert reading["credential_state"] == "ok" and reading["identity"] == "b@x.com"
    assert ledger.reading_for(tmp_path, "agy-b-x-com", False)["credential_state"] == "missing"


def test_antigravity_kind_round_trips_with_no_profile_directory():
    account = ProviderAccount(id="agy-a-x-com", name="a@x.com", provider="antigravity")
    assert ProviderAccount(**account.model_dump()) == account
    assert has_profile_dir("antigravity") is False and profile_dir_for(account) == ""
    switch = ProviderAccountSwitchConfig(active_antigravity="agy-a-x-com")
    assert switch.active_for("antigravity") == "agy-a-x-com" and pointer_field("antigravity") == "active_antigravity"
    row = AccountUsage(id=account.id, name=account.name, provider="antigravity", credential_state="ok")
    assert AccountUsage(**row.model_dump()).provider == "antigravity"


@pytest.mark.usefixtures("no_builtin_default_login")
def test_poller_reads_an_antigravity_account_without_any_http_call(tmp_path, monkeypatch):
    from src.config import settings
    from src.core.agy import accounts as agy_accounts

    write_state(tmp_path, 7, email="a@x.com", written_at=NOW.timestamp(), plan_tier="pro",
                quota={"gemini-5h": {"remaining_fraction": 0.5, "reset_time": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()}})
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: tmp_path)
    monkeypatch.setattr(agy_accounts, "has_copy", lambda account_id: True)
    account = ProviderAccount(id="agy-a-x-com", name="a@x.com", provider="antigravity")

    def no_http(*args, **kwargs):
        raise AssertionError("an antigravity account must never hit an HTTP usage call")

    poller = LedgerPoller(list_accounts=lambda path: [account], claude_fetch=no_http, codex_fetch=no_http,
                          client_factory=lambda: None, config_path=lambda: tmp_path / "config.json")
    asyncio.run(poller.run_pass())
    row = poller.snapshot().accounts[0]
    assert row.provider == "antigravity" and row.credential_state == "ok"
    assert row.identity == "a@x.com" and row.plan == "pro"
    assert [(w.kind, w.used_pct) for w in row.windows] == [("gemini-5h", 50.0)]
