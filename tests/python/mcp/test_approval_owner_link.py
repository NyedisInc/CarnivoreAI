
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_oal_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_oal_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.api import agent_action_routes, approval_link_routes, session_dialog_routes  # noqa: E402
from src.api.auth import create_access_token, create_refresh_token  # noqa: E402
from src.core.mcp.events import owner_link  # noqa: E402
from src.core.mcp.events.approval_push import ApprovalPush  # noqa: E402
from src.core.mcp.events.catalog import EVENT_AGENT_MESSAGE  # noqa: E402
from src.core.mcp.events.dispatcher import EventDispatcher  # noqa: E402
from src.core.mcp.events.rpc import handle_event_rpc  # noqa: E402
from src.core.mcp.events.store import SubscriptionStore  # noqa: E402
from tests.python.mcp.test_mcp_events import FakeClock, MockCallbackServer, _external_caller, _make_secret  # noqa: E402

FP = "ab" * 32
PRINCIPAL = "mcp-token:tok_me"


def _action() -> Dict[str, Any]:
    return {"id": "act_1", "source": "agent_action", "host": "local", "session_id": "ses_t", "session_name": "worker", "project": "proj",
            "kind": "session_stop", "caller": "lead", "action": "session_stop", "summary": "stop ses_t", "question": "stop ses_t",
            "display": {"consequences": ["the session ends"]}, "confirm_text": None}


def _dialog(**over: Any) -> Dict[str, Any]:
    return {"id": f"dlg:ses_d:{FP[:12]}", "source": "dialog", "host": "local", "session_id": "ses_d", "session_name": "dev", "project": "proj",
            "kind": "permission", "question": "Run rm -rf build?", "fingerprint": FP, "options": [], "plain_yes": "Yes", "plain_no": "No",
            "has_other": False, "multi_select": False, **over}


class FakeInbox:

    def __init__(self, *items: Dict[str, Any]) -> None:
        self.items = list(items)

    async def list_items(self) -> List[Dict[str, Any]]:
        return list(self.items)


@pytest.fixture
def rig(monkeypatch):
    from src.config import settings

    tmp = Path(tempfile.mkdtemp(prefix="cc_oal_cfg_"))
    (tmp / "config.json").write_text(json.dumps({"agents": {}}))
    monkeypatch.setattr(settings, "auth_config_file", str(tmp / "config.json"))
    settings._auth_config_cache = None
    store = owner_link.LinkStore()
    owner_link.set_store(store)
    calls: List[tuple] = []

    async def decide(action_id, approve, typed=None):
        calls.append(("decide", action_id, approve))
        inbox.items = [i for i in inbox.items if i["id"] != action_id]
        return {}

    async def answer(request, session_id, body):
        calls.append(("answer", session_id, body.choice.model_dump(exclude_none=True)))
        inbox.items = [i for i in inbox.items if i["session_id"] != session_id]

    monkeypatch.setattr(agent_action_routes, "_decide", decide)
    monkeypatch.setattr(session_dialog_routes, "answer_session_dialog", answer)
    inbox = FakeInbox()
    app = FastAPI()
    app.state.approvals_inbox = inbox
    app.include_router(approval_link_routes.router, prefix="/api/v1")
    jwt, _ttl = create_access_token()
    client = TestClient(app)
    yield type("Rig", (), {"client": client, "inbox": inbox, "store": store, "calls": calls,
                           "auth": {"Authorization": f"Bearer {jwt}"}})
    owner_link.set_store(None)


def _mint(rig, item) -> str:
    token, _ = rig.store.mint(source=item["source"], item_id=item["id"], fingerprint=str(item.get("fingerprint") or item["id"]), principal=PRINCIPAL)
    return token


def _resolve(rig, token, ids, headers=None, **extra):
    return rig.client.post("/api/v1/approval-links/resolve", json={"token": token, "choice_ids": ids, **extra},
                           headers=rig.auth if headers is None else headers)


def test_approve_and_deny_agent_action(rig):
    for ids, expect in ((["approve"], True), (["deny"], False)):
        rig.inbox.items = [_action()]
        r = _resolve(rig, _mint(rig, _action()), ids)
        assert r.status_code == 200 and r.json()["resolved"] is True
        assert rig.calls[-1] == ("decide", "act_1", expect)


def test_dialog_approve_deny_cancel_and_multiple_choice(rig):
    for ids, choice in ((["approve"], {"plain": "yes"}), (["deny"], {"plain": "no"}), (["cancel"], {"dismiss": True})):
        item = _dialog()
        rig.inbox.items = [item]
        assert _resolve(rig, _mint(rig, item), ids).status_code == 200
        assert rig.calls[-1] == ("answer", "ses_d", choice)
    pick = _dialog(plain_yes=None, plain_no=None, options=["Red", "Blue (Recommended)"], has_other=True)
    rig.inbox.items = [pick]
    assert _resolve(rig, _mint(rig, pick), ["opt:1"]).status_code == 200
    assert rig.calls[-1][2] == {"option": "Blue (Recommended)"}
    rig.inbox.items = [pick]
    assert _resolve(rig, _mint(rig, pick), ["other"], text="Green").status_code == 200
    assert rig.calls[-1][2] == {"other": "Green"}
    multi = _dialog(plain_yes=None, plain_no=None, options=["A", "B", "C"], multi_select=True)
    rig.inbox.items = [multi]
    assert _resolve(rig, _mint(rig, multi), ["opt:0", "opt:2"]).status_code == 200
    assert rig.calls[-1][2] == {"options": ["A", "C"]}


def test_a_choice_the_server_did_not_offer_is_refused_and_the_link_stays_live(rig):
    item = _dialog()
    rig.inbox.items = [item]
    token = _mint(rig, item)
    for bad in (["opt:0"], ["approve", "deny"], ["nope"]):
        assert _resolve(rig, token, bad).status_code == 422
    assert rig.calls == []
    assert _resolve(rig, token, ["approve"]).status_code == 200


def test_reused_link_changes_nothing(rig):
    rig.inbox.items = [_action()]
    token = _mint(rig, _action())
    assert _resolve(rig, token, ["approve"]).status_code == 200
    rig.inbox.items = [_action()]
    again = _resolve(rig, token, ["approve"])
    assert again.status_code == 409 and again.json()["detail"]["code"] == "link_used"
    assert len(rig.calls) == 1


def test_stale_item_resolved_elsewhere_changes_nothing(rig):
    rig.inbox.items = []
    token = _mint(rig, _action())
    r = _resolve(rig, token, ["approve"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "approval_stale"
    assert rig.calls == []
    assert _resolve(rig, token, ["approve"]).json()["detail"]["code"] == "link_revoked"
    changed = _dialog(fingerprint="cd" * 32)
    rig.inbox.items = [changed]
    assert _resolve(rig, _mint(rig, _dialog()), ["approve"]).json()["detail"]["code"] == "approval_stale"
    assert rig.calls == []


def test_expired_link_changes_nothing(rig):
    clock = FakeClock()
    store = owner_link.LinkStore(clock=clock, ttl=60)
    owner_link.set_store(store)
    rig.inbox.items = [_action()]
    token, _ = store.mint(source="agent_action", item_id="act_1", fingerprint="act_1", principal=PRINCIPAL)
    clock.advance(61)
    r = _resolve(rig, token, ["approve"])
    assert r.status_code == 409 and r.json()["detail"]["code"] == "link_expired"
    assert rig.calls == []


def test_link_without_owner_auth_is_refused(rig):
    rig.inbox.items = [_action()]
    token = _mint(rig, _action())
    assert _resolve(rig, token, ["approve"], headers={}).status_code == 401
    assert rig.client.post("/api/v1/approval-links/lookup", json={"token": token}).status_code == 401
    refresh, _, _ = create_refresh_token()
    assert _resolve(rig, token, ["approve"], headers={"Authorization": f"Bearer {refresh}"}).status_code == 401
    assert rig.calls == [] and rig.store.peek(token).status == owner_link.LIVE


def test_external_token_and_api_key_cannot_resolve(rig):
    rig.inbox.items = [_action()]
    token = _mint(rig, _action())
    for bearer in ("tok_1e56cd13c9be", "tok_" + "a" * 40, "cak_" + "b" * 40):
        r = _resolve(rig, token, ["approve"], headers={"Authorization": f"Bearer {bearer}"})
        assert r.status_code in (401, 403), bearer
    assert rig.calls == [] and rig.store.peek(token).status == owner_link.LIVE
    seen = rig.client.post("/api/v1/approval-links/lookup", json={"token": token}, headers=rig.auth)
    assert seen.status_code == 200 and [c["id"] for c in seen.json()["choices"]] == ["approve", "deny"]
    assert rig.store.peek(token).status == owner_link.LIVE


def test_no_mcp_tool_lets_a_token_approve_deny_or_answer_a_link():
    from src.core.mcp.tools import tool_names

    assert not [n for n in tool_names() if "approval_link" in n or "owner_link" in n]
    assert "approval-links" not in " ".join(r.path for r in __import__("src.api.mcp_routes", fromlist=["router"]).router.routes)


@pytest.mark.asyncio
async def test_envelope_goes_once_over_the_one_bridge_with_plain_text(tmp_path):
    clock = FakeClock()
    me = _external_caller("tok_me", "chatgpt-tunnel")
    url, secret = "https://connectors.example.com/webhook/bridge", _make_secret(32, seed=7)
    receiver = MockCallbackServer({url: [secret]})
    store = SubscriptionStore(tmp_path, clock=clock)
    disp = EventDispatcher(store_getter=lambda: store, transport=receiver.transport, enabled_check=lambda: True,
                           principal_active=lambda _p: True, retry_delays=(0.01,), clock=clock, sleep=lambda _s: asyncio.sleep(0))
    sub = await handle_event_rpc(1, "events/subscribe", {"name": EVENT_AGENT_MESSAGE, "arguments": {},
                                                          "delivery": {"mode": "webhook", "url": url, "secret": secret}}, me, dispatcher=disp)
    assert "result" in sub
    receiver.requests.clear()
    pick = _dialog(plain_yes=None, plain_no=None, options=["Red", "Blue (Recommended)"], has_other=False)
    links = owner_link.LinkStore(clock=clock)
    inbox = FakeInbox(pick, {**_dialog(id="dlg:x:y"), "source": "startup_prompt"})
    push = ApprovalPush(get_inbox=lambda: inbox, get_dispatcher=lambda: disp, base_url=lambda: "https://carnivore.example", links=links)
    assert await push.push({pick["id"], "dlg:x:y"}) == 1
    await disp.join()
    assert await push.push({pick["id"]}) == 1
    await disp.join()
    sent = [r["payload"]["data"] for r in receiver.requests if r["payload"].get("type") != "verification"]
    assert len(sent) == 1, "one delivery over the one bridge, the second offer deduplicated by event id"
    data = sent[0]
    assert data["source"] == "approval" and data["session_id"] == "ses_d" and data["project"] == "proj"
    approval = data["approval"]
    assert approval["approval_id"] == pick["id"] and approval["fingerprint"] == FP and approval["recommended"] == "Blue (Recommended)"
    assert [c["label"] for c in approval["choices"]] == ["Red", "Blue (Recommended)", "cancel"]
    assert approval["link"].startswith("https://carnivore.example/#approval-link/") and approval["owner_approval_required"] is True
    assert isinstance(data["text"], str) and "Run rm -rf build?" in data["text"] and approval["link"] in data["text"]
    assert "does not approve anything" in data["text"]
    token = approval["link"].rsplit("/", 1)[1]
    assert links.peek(token).item_id == pick["id"]
    logged = json.dumps([e.data for e in store.replay_since(store.list_active(event_name=EVENT_AGENT_MESSAGE)[0], "0")[0]])
    assert token not in logged and "approval-link" not in logged and '"link": ""' in logged
    push.on_lost([("dialog", pick["id"])])
    with pytest.raises(owner_link.LinkError):
        links.peek(token)


def test_correlation_sends_only_ids_never_a_free_text_brief():
    from src.core.mcp.events.approval_push import _correlation

    brief = "Deploy the thing and email everyone secret plans " * 20
    corr = _correlation({"args": {"task": brief, "thread_id": "thr_1"}})
    assert corr == {"thread_id": "thr_1", "task": None}
    assert _correlation({"args": {"task": brief, "card_id": 1915}})["task"] == "1915"


def test_default_link_origin_is_the_configured_server_port(monkeypatch):
    from src.config import settings
    from src.core.mcp.events.approval_push import link_url

    monkeypatch.setattr(settings, "port", 8123)
    assert link_url(None, "t") == "http://localhost:8123/#approval-link/t"
    assert link_url("javascript:x", "t").startswith("http://localhost:8123/")
    assert link_url("https://c.example/", "t") == "https://c.example/#approval-link/t"
