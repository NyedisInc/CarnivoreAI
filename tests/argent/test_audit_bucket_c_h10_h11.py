
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from src.core.argent import cost_poller, fallback_spend, row_state
from src.core.argent.client import ArgentError
from src.core.argent.fallback_spend import CursorStore, SpendSession
from src.core.budget_hold.store import HoldStore
from src.core.session_token_usage.per_request import RequestUsageRow
from src.core.session_token_usage.reader import SessionSubject


def _resp(status: int, body: dict):
    return SimpleNamespace(status=status, body=body)


def test_h10_cost_poller_skips_rollout_holds_and_never_clears_or_queries_them(tmp_path, monkeypatch):
    holds = HoldStore(tmp_path / "argent.db")
    holds.set_hold("wi_real", "real item", ["ses_1"], tenant_id="t1")
    holds.set_hold("rollout:ses_2", "Gateway rollout restart", ["ses_2"], tenant_id="t1")

    queried_items = []

    class FakeClient:
        async def get(self, path, params=None):
            if path == "/v1/my/budgets/status":
                queried_items.append(params["work_item_id"])
                return _resp(200, {"held": False, "state": "ok", "cap_micros": 1000, "spent_micros": 0})
            if path == "/v1/my/cost":
                return _resp(200, {"rows": [], "price_per_mtok": {}})
            return _resp(404, {"code": "not_found"})

    published = {}
    monkeypatch.setattr(cost_poller, "_publish", lambda w, r, entries, cs, ci, a: published.update(entries))
    monkeypatch.setattr(cost_poller, "_viewer_name", lambda: "tester")
    monkeypatch.setattr(cost_poller, "_item_name", lambda tenant, item: asyncio.sleep(0, result=item))

    asyncio.run(cost_poller.poll_once(FakeClient(), "t1", [], holds=holds, cursors=CursorStore(tmp_path)))

    assert queried_items == ["wi_real"]
    assert "rollout:ses_2" not in queried_items
    assert "rollout:ses_2" not in published
    assert holds.holds_for("ses_2") == [("rollout:ses_2", "Gateway rollout restart")]
    assert holds.holds_for("ses_1") == []


def test_h11_fallback_spend_pending_does_not_advance_cursor_past_post_mint_rows(tmp_path, monkeypatch):
    mint = 1_770_000_000.0
    pre_ts = datetime.fromtimestamp(mint - 120.0, tz=timezone.utc).isoformat()
    post_ts = datetime.fromtimestamp(mint + 30.0, tz=timezone.utc).isoformat()

    rows = [
        RequestUsageRow(
            request_id="req_pre",
            message_id="msg_pre",
            agent_id="",
            workflow="main",
            model="claude-sonnet-5",
            input_tokens=10,
            output_tokens=5,
            cache_creation_tokens=0,
            cache_read_tokens=0,
            timestamp=pre_ts,
        ),
        RequestUsageRow(
            request_id="req_post",
            message_id="msg_post",
            agent_id="",
            workflow="main",
            model="claude-sonnet-5",
            input_tokens=20,
            output_tokens=10,
            cache_creation_tokens=0,
            cache_read_tokens=0,
            timestamp=post_ts,
        ),
    ]

    state = {"status": row_state.PENDING}
    monkeypatch.setattr(row_state, "lookup", lambda tenant, tmux: {"ref": "ref_1", "state": state["status"]})
    monkeypatch.setattr(row_state, "mint_epoch", lambda tenant, ref: mint)
    monkeypatch.setattr(fallback_spend, "read_session_requests",
                        lambda subject, since=None, limit=500, projects_dir=None: SimpleNamespace(
                            state="ok",
                            requests=[r for r in rows if not since or r.timestamp >= since],
                        ))
    monkeypatch.setattr(fallback_spend.timeline, "current", lambda tenant, ref: [])

    posted = []
    gateway_mode = {"fail": True}

    class FakeClient:
        async def get(self, path, params=None):
            if path.endswith("/gateway"):
                if gateway_mode["fail"]:
                    raise ArgentError(503, "unavailable", "transient")
                return _resp(200, {"count": 0, "first_metered_at": None})
            if path.endswith("/usage/request-ids"):
                return _resp(200, {"items": list(posted)})
            return _resp(200, {})

        async def post(self, path, json=None):
            posted.extend(t["request_id"] for t in (json or {}).get("turns", []))
            return _resp(200, {"accepted": len((json or {}).get("turns", []))})

    cursors = CursorStore(tmp_path)
    session = SpendSession(key="ses_1", tmux="carnivore_1", subject=SessionSubject("claude", "u1", "/tmp"))

    sent_1 = asyncio.run(fallback_spend.report_session(
        FakeClient(), "t1", session, cursors, clock=lambda: mint + 40.0
    ))
    assert sent_1 == 1
    assert posted == ["req_pre"]
    cursor_after_1 = cursors.get("t1", "ses_1")
    assert cursor_after_1 is not None and cursor_after_1 < post_ts

    state["status"] = row_state.NOT_TETHERED
    gateway_mode["fail"] = False
    sent_2 = asyncio.run(fallback_spend.report_session(
        FakeClient(), "t1", session, cursors, clock=lambda: mint + 200.0
    ))
    assert sent_2 == 1
    assert posted == ["req_pre", "req_post"]
    assert cursors.get("t1", "ses_1") == post_ts


def test_h11_fallback_spend_pending_with_only_post_mint_rows_leaves_cursor_untouched(tmp_path, monkeypatch):
    mint = 1_770_000_000.0
    post_ts = datetime.fromtimestamp(mint + 30.0, tz=timezone.utc).isoformat()
    rows = [
        RequestUsageRow(
            request_id="req_only_post",
            message_id="msg_only_post",
            agent_id="",
            workflow="main",
            model="claude-sonnet-5",
            input_tokens=20,
            output_tokens=10,
            cache_creation_tokens=0,
            cache_read_tokens=0,
            timestamp=post_ts,
        ),
    ]
    monkeypatch.setattr(row_state, "lookup", lambda tenant, tmux: {"ref": "ref_2", "state": row_state.PENDING})
    monkeypatch.setattr(row_state, "mint_epoch", lambda tenant, ref: mint)
    monkeypatch.setattr(fallback_spend, "read_session_requests",
                        lambda subject, since=None, limit=500, projects_dir=None: SimpleNamespace(state="ok", requests=rows))
    monkeypatch.setattr(fallback_spend.timeline, "current", lambda tenant, ref: [])

    class FailGatewayClient:
        async def get(self, path, params=None):
            if path.endswith("/gateway"):
                raise ArgentError(503, "unavailable", "transient")
            return _resp(200, {"request_ids": []})

    cursors = CursorStore(tmp_path)
    session = SpendSession(key="ses_2", tmux="carnivore_2", subject=SessionSubject("claude", "u2", "/tmp"))
    sent = asyncio.run(fallback_spend.report_session(
        FailGatewayClient(), "t1", session, cursors, clock=lambda: mint + 40.0
    ))
    assert sent == 0
    assert cursors.get("t1", "ses_2") is None
