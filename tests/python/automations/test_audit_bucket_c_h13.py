
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core.automations import gates, models as m, schedule, scheduler, store as auto_store
from src.core.automations.store_schema import storage_for
from src.core.byoai import contracts
from src.core.byoai.native import claude_cli, codex_cli


def _storage(tmp_path: Path):
    return storage_for(tmp_path)


def test_h13_cron_over_8_days_out_cannot_bypass_15_min_floor():
    now = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc).timestamp()
    with pytest.raises(schedule.AutomationInvalid, match="15 minutes"):
        schedule.compile_cron("* * 1 * *", now=now)


def test_h13_update_clears_retry_and_claim_due_checks_retry_max_and_spends(tmp_path, monkeypatch):
    monkeypatch.setitem(gates.targets.RUNNERS, "swarm_card", lambda *a, **k: None)
    monkeypatch.setitem(gates.targets.RUNNERS, "recipe", lambda *a, **k: None)
    st = auto_store.AutomationStore(_storage(tmp_path))
    auto = st.create(
        name="retry-test",
        cron="0 * * * *",
        target={"kind": "swarm_card", "project_id": 1, "title": "t", "summary": "s", "text": "x"},
        enabled=True,
        retry_max=3,
    )
    aid = auto["automation_id"]
    now = 1_770_000_000.0
    def set_retry(due_at: float, attempt: int):
        with st._storage.connect(write=True) as conn:
            conn.execute("UPDATE automations SET retry_due_at = ?, retry_attempt = ? WHERE automation_id = ?", (due_at, attempt, aid))

    def get_retry():
        with st._storage.connect(write=False) as conn:
            row = conn.execute("SELECT retry_due_at, retry_attempt FROM automations WHERE automation_id = ?", (aid,)).fetchone()
            return row[0], row[1]

    set_retry(now + 60.0, 1)
    assert get_retry() == (now + 60.0, 1)

    st.update(aid, st.get(aid)["revision"], enabled=False)
    assert get_retry() == (None, 0)

    st.update(aid, st.get(aid)["revision"], enabled=True)
    set_retry(now + 60.0, 1)
    st.update(aid, st.get(aid)["revision"], retry_max=0)
    assert get_retry() == (None, 0)

    st.update(aid, st.get(aid)["revision"], retry_max=0, target={"kind": "recipe", "recipe": "scrooge"})
    set_retry(now - 10.0, 1)
    claimed = st.claim_due(now, "boot-1")
    assert all(r["trigger"] != "retry" for r in claimed)
    assert get_retry() == (None, 0)


def test_h13_claimed_counts_toward_live_and_run_now_cleans_up_on_dispatch_error(tmp_path, monkeypatch):
    monkeypatch.setitem(gates.targets.RUNNERS, "swarm_card", lambda *a, **k: None)
    st = auto_store.AutomationStore(_storage(tmp_path))
    auto = st.create(
        name="run-now-test",
        cron="0 * * * *",
        target={"kind": "swarm_card", "project_id": 1, "title": "t", "summary": "s", "text": "x"},
        enabled=True,
    )
    aid = auto["automation_id"]

    live = [
        {"run_id": "r1", "automation_id": aid, "status": m.CLAIMED, "seq": 1},
        {"run_id": "r2", "automation_id": aid, "status": m.CLAIMED, "seq": 2},
    ]
    verdict, _notes = gates.evaluate(auto, live[1], live)
    assert verdict is not None and verdict.reason == m.R_PREV_RUNNING

    sched = scheduler.Scheduler(SimpleNamespace(), st, clock=lambda: 1_770_000_000.0)
    assert isinstance(sched._dispatch_lock, asyncio.Lock)

    async def boom_dispatch(run, by=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(sched, "_dispatch", boom_dispatch)
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(sched.run_now(aid))

    runs = st.runs(aid)
    assert len(runs) == 1 and runs[0]["status"] == m.FAILED and runs[0]["reason"] == "dispatch_error"
    assert st.live_runs() == []


def test_h13_sequence_plan_usage_floor_applies_if_any_step_spends_plan(monkeypatch):
    from src.core.byoai.native import claude_cli as _cc
    from src.core.provider_ledger import refresh_guard
    from src.core.swarm.cards import capacity

    monkeypatch.setattr(gates.pause, "is_paused", lambda: False)
    monkeypatch.setattr(gates.targets, "VALIDATORS", {})
    monkeypatch.setattr(capacity, "account_for", lambda x: "acct-plan")
    monkeypatch.setattr(_cc, "_login_unusable", lambda profile, aid: None)
    monkeypatch.setattr(refresh_guard, "busy_reason", lambda p: None)
    monkeypatch.setattr(capacity, "usage_state", lambda a: SimpleNamespace(pct=95.0, floor=True))

    auto = {
        "automation_id": "a1",
        "enabled": True,
        "target": {
            "kind": "sequence",
            "steps": [
                {"kind": "recipe", "recipe": "scrooge"},
                {"kind": "card_create", "project_id": 1, "title": "done"},
            ],
        },
    }
    run = {"run_id": "r1", "automation_id": "a1", "status": m.CLAIMED, "trigger": "schedule", "seq": 1}
    verdict, notes = gates.evaluate(auto, run, [run])
    assert verdict is not None and verdict.status == m.SKIPPED and verdict.reason == m.R_USAGE
    assert notes.get("usage") == 95.0


def test_h13_codex_cli_refuses_max_budget_usd_and_claude_cli_passes_max_turns(tmp_path, monkeypatch):
    conn_codex = contracts.Connection(id="c1", preset="codex_cli")
    target_codex = contracts.Target(connection=conn_codex, model="gpt-5-codex")
    req = contracts.AgentRequest(prompt="hi", cwd=str(tmp_path), max_budget_usd=1.25)
    with pytest.raises(contracts.Unsupported) as exc_info:
        asyncio.run(codex_cli.run_agent(target_codex, None, req))
    assert "budget" not in str(exc_info.value).lower()

    argv = claude_cli.build_args(model="claude-sonnet-5", isolate=True, tools_off=False, max_turns=7)
    assert "--max-turns" in argv
    idx = argv.index("--max-turns")
    assert argv[idx + 1] == "7"

    captured = {}

    async def fake_run(conn, args_in, prompt, cwd, timeout_s):
        captured["argv"] = args_in
        return "ok", contracts.Usage(), {}

    monkeypatch.setattr(claude_cli, "_run", fake_run)

    conn_claude = contracts.Connection(id="c2", preset="claude_cli")
    target_claude = contracts.Target(connection=conn_claude, model="claude-sonnet-5")
    creq = contracts.AgentRequest(prompt="hi", cwd=str(tmp_path), max_turns=4)
    asyncio.run(claude_cli.run_agent(target_claude, None, creq))
    assert "--max-turns" in captured["argv"]
    assert captured["argv"][captured["argv"].index("--max-turns") + 1] == "4"
