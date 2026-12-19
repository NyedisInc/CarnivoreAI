
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.core.mcp import automation_tools, pending, protocol, tools
from src.core.mcp.approvals import runtime
from src.core.mcp.common import ToolError
from src.core.swarm import lead_audit, lead_burst, lead_tools
from tests.python.swarm.test_lead_lockdown import _pane, _refuse, env  # noqa: F401


@pytest.fixture()
def lock(env):  # noqa: F811
    return env


@pytest.fixture()
def sinks(monkeypatch):
    from src.core.app_alerts import service
    from src.core.swarm import thread_port

    alerts, cards = [], []
    monkeypatch.setattr(service, "raise_alert", lambda key, **kw: alerts.append((key, kw)))

    class Port:
        async def post_card(self, thread_key, kind, title, text, ref):
            cards.append((thread_key, kind, ref, text))
            return 1

    monkeypatch.setattr(thread_port, "get", lambda: Port())
    return SimpleNamespace(alerts=alerts, cards=cards)


def test_three_refusals_in_ten_minutes_raise_one_alert_and_one_card(lock, sinks):
    pk = _pane("pk")
    for _ in range(2):
        assert _refuse(pk, "delegate") is not None
    assert sinks.alerts == [] and sinks.cards == []
    assert _refuse(pk, "session_create") is not None
    assert len(sinks.alerts) == 1 and sinks.alerts[0][0] == f"{lead_burst.ALERT_PREFIX}{lock.agents['pk']}"
    assert sinks.alerts[0][1]["params"]["tool"] == "session_create"
    assert len(sinks.cards) == 1 and sinks.cards[0][0] == lead_burst._thread_key(lock.agents["pk"]) and sinks.cards[0][0]
    assert sinks.cards[0][2].startswith(f"{lead_burst.CARD_PREFIX}{lock.agents['pk']}:") and "session_create" in sinks.cards[0][3]
    assert _refuse(pk, "delegate") is not None
    assert len(sinks.alerts) == 1 and len(sinks.cards) == 1
    lock.modes["company"] = lead_tools.AUDIT
    for _ in range(4):
        assert _refuse(_pane("acme"), "delegate") is None
    assert len(sinks.alerts) == 1


def test_tools_list_hides_what_a_lead_can_never_call_only_under_enforce(lock):
    def names(caller):
        return {d["name"] for d in tools.tool_definitions(caller)}

    pk, loki = names(_pane("pk")), names(_pane("loki"))
    assert {"delegate", "session_send_keys", "session_shell_get"}.isdisjoint(pk)
    assert {"swarm_spawn", "crosstalk_send", "automation_update", "browser_open", "swarm_roster", "swarm_lockdown_log"} <= pk
    assert {"delegate", "session_send_keys"} <= loki
    enforced = protocol.tool_fingerprint(_pane("pk"))
    lock.modes["project"] = lead_tools.AUDIT
    assert "delegate" in names(_pane("pk"))
    assert protocol.tool_fingerprint(_pane("pk")) != enforced


def _item(caller_name: str, tool: str, args: dict) -> pending.PendingAction:
    async def run():
        return {"content": [{"type": "text", "text": "ran"}]}

    return pending.PendingAction(id="act_1", created_at=0.0, caller_session_id=f"ses_{caller_name}", caller_tmux=f"cloude_{caller_name}",
                                 target_session_id="", target_tmux="", action=tool, args_summary="", execute=run, tool=tool, tool_args=args)


def test_an_approval_is_judged_again_at_the_click(lock):
    app = SimpleNamespace(state=SimpleNamespace(session_manager=None))
    refused = asyncio.run(runtime.recheck(app, _item("pk", "delegate", {"command": "ls"})))
    assert refused.startswith("delegate is refused for a project agent")
    assert asyncio.run(runtime.recheck(app, _item("loki", "delegate", {"command": "ls"}))) == ""
    assert asyncio.run(runtime.recheck(app, _item("pk", "swarm_spawn", {}))) == ""


def test_automation_update_without_a_target_is_judged_on_the_stored_one(lock, monkeypatch):
    stored = {"target": {"kind": "swarm_card"}}

    async def fake_stored(manager, automation_id, revision=None):
        if automation_id == "aut_gone":
            raise ToolError("not_found")
        return stored

    monkeypatch.setattr(automation_tools, "_stored", fake_stored)
    pk = _pane("pk")
    assert _refuse(pk, "automation_update", {"automation_id": "aut_1", "revision": 2, "name": "n"}) is None
    stored["target"] = {"kind": "command", "command": "rm -rf x"}
    assert "automation_update is refused" in _refuse(pk, "automation_update", {"automation_id": "aut_1", "revision": 2, "name": "n"})
    assert _refuse(pk, "automation_update", {"automation_id": "aut_gone", "revision": 2, "name": "n"}) is not None


def test_a_lead_answers_the_owners_mcp_client_but_not_a_plain_session(lock, monkeypatch):
    from src.core.crosstalk import store as ct_store

    parents = {"m-tunnel": {"sender_key": "mcp-token:tok_1"}, "m-plain": {"sender_key": "uuid-plain"}}
    monkeypatch.setattr(ct_store, "get", lambda message_id: parents.get(message_id))
    assert _refuse(_pane("pk"), "crosstalk_reply", {"message_id": "m-tunnel", "text": "done"}) is None
    assert "target is not a Swarm agent" in _refuse(_pane("pk"), "crosstalk_reply", {"message_id": "m-plain", "text": "x"})


def test_owner_route_writes_the_flag_and_refuses_a_key_and_the_log_filters(lock, tmp_path, monkeypatch):
    from fastapi import HTTPException

    from src.api import swarm_lockdown_routes as routes
    from src.config import settings

    path = tmp_path / "config.json"
    path.write_text(json.dumps({"lead_lockdown": {"alpha": "enforce"}, "other": {"kept": 1}}))
    monkeypatch.setattr(settings, "auth_config_file", str(path), raising=False)
    settings.drop_auth_config_cache()
    try:
        asyncio.run(routes.put_lockdown(routes.LockdownModes(project="enforce")))
        doc = json.loads(path.read_text())
        assert doc["lead_lockdown"] == {"alpha": "enforce", "project": "enforce"} and doc["other"] == {"kept": 1}
    finally:
        settings.drop_auth_config_cache()
    with pytest.raises(ValidationError):
        routes.LockdownModes(project="loose")
    key = SimpleNamespace(credentials="cak_x")
    for request, creds in ((SimpleNamespace(scope={}), key), (SimpleNamespace(scope={"via_peer_link": True}), None)):
        with pytest.raises(HTTPException) as caught:
            asyncio.run(routes.owner_only(request, creds))
        assert caught.value.status_code == 403
    asyncio.run(routes.owner_only(SimpleNamespace(scope={}), SimpleNamespace(credentials="eyJ.owner")))
    _refuse(_pane("pk"), "delegate")
    _refuse(_pane("acme"), "session_create")
    rows = asyncio.run(routes.get_lockdown_log(limit=10, agent_id=lock.agents["pk"], rule=None, since=None))["rows"]
    assert [r["tool"] for r in rows] == ["delegate"]
    assert len(lead_audit.recent(10)) == 2

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.auth import require_auth

    mini = FastAPI()
    mini.dependency_overrides[require_auth] = lambda: {"sub": "owner"}
    mini.include_router(routes.router, prefix="/api/v1")
    r_get = TestClient(mini).get("/api/v1/swarm/lockdown")
    assert r_get.status_code == 200 and "modes" in r_get.json()
