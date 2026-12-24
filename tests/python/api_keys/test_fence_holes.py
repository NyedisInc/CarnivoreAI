
from __future__ import annotations

from types import SimpleNamespace

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from src.api import peer_auth, preferences_routes, setup_routes
from src.core.api_keys import fence
from src.core.federation import peer_token
from tests.python.api_keys.conftest import bearer
from tests.test_route_auth_inventory import _walk

V1 = "/api/v1"


@pytest.fixture
def key(key_store) -> str:
    return key_store.create("stolen")[1]


def _refused(client: TestClient, key: str, *calls: str) -> None:
    for call in calls:
        method, path = call.split(" ", 1)
        r = client.request(method, V1 + path, json={}, headers=bearer(key))
        assert r.status_code == 403, (call, r.status_code, r.text)
        detail = r.json()["detail"]
        assert detail["reason"] == fence.REASON and "sign in to carnivore" in detail["detail"], (call, detail)


def test_a_key_cannot_join_or_leave_a_pack(client, key):
    _refused(client, key, "POST /computers/join", "POST /computers/join/look", "GET /computers/join", "POST /computers/leave")


def test_a_key_cannot_pair_or_unpair_a_computer_over_ssh(client, key):
    _refused(client, key, "POST /federation/peers/pair", "POST /federation/peers/pair/confirm",
             "DELETE /federation/peers/abc", "PATCH /federation/settings")


def test_a_key_cannot_use_a_paired_computers_routes_to_push_a_login_or_a_setup_in(client, key):
    _refused(client, key, "POST /federation/pack/credentials", "POST /federation/pack/gh-login",
             "POST /federation/pack/global/apply", "POST /federation/pack/skills/apply", "POST /federation/argent/credential")


def test_a_key_cannot_approve_a_card_or_switch_the_approval_gate_off(client, key):
    _refused(client, key, "GET /agent-actions", "POST /agent-actions/act_1/approve", "POST /agent-actions/act_1/deny",
             "PUT /agent-actions/settings")


def test_a_key_cannot_answer_the_other_questions_put_to_the_owner(client, key):
    _refused(client, key, "POST /sessions/ses_1/dialog/answer", "POST /sessions/ses_1/dialog/answer-all",
             "POST /worktrees/setup/approve", "POST /argent/writeback/1/approve", "POST /launch-profiles/resume-prefixes",
             "PUT /swarm/cards/grants/project:1", "PUT /swarm/cards/rules/1", "POST /swarm/cards/suggestions/1",
             "POST /swarm/cards/1/done", "POST /swarm/cards/1/column", "POST /swarm/cards/1/send-back")


def test_a_key_cannot_edit_the_command_allow_list(client, key):
    _refused(client, key, "PUT /automation-commands", "GET /automation-commands")


def test_a_key_cannot_change_pack_trust_logins_or_takeover(client, key):
    _refused(client, key, "PUT /pack/relay-consent", "PUT /pack/relay/acct", "PUT /pack/successors", "PUT /pack/eligible",
             "PUT /pack/machines/self/restrictions", "PUT /pack/master", "PUT /pack/link-peers", "POST /pack/gh-login",
             "PUT /pack/global-sync", "POST /pack/skills/claude/x/held", "PUT /pack/tracks-master", "PUT /pack/reconnect")


def test_a_key_cannot_touch_any_mcp_admin_switch(client, key):
    _refused(client, key, "PUT /mcp-admin/events", "PUT /mcp-admin/agent-notify", "PUT /mcp-admin/bridge-migration",
             "POST /mcp-admin/bridge-migration/run", "PUT /mcp-admin/tools")


def test_a_key_cannot_switch_the_other_guards_off(client, key, monkeypatch):
    monkeypatch.setattr(setup_routes, "current_exposure", lambda: SimpleNamespace(wizard_requires_auth=True))
    _refused(client, key, "PATCH /config/settings", "GET /config/settings", "POST /setup/apply",
             "PUT /swarm/settings", "PUT /swarm/switch", "PUT /projects/app/air-gap")


def test_a_key_cannot_add_a_login_a_computer_or_an_outbound_credential(client, key):
    _refused(client, key, "POST /provider-ledger/setup/claude/sign-in", "POST /provider-ledger/accounts/a/activate",
             "POST /argent/login/start", "POST /ai/connections", "PUT /ai/routing/defaults/chat", "POST /hosts",
             "PUT /cplugs/share/secrets/token", "POST /messaging/providers", "POST /messaging/bindings",
             "POST /notifications/destinations", "PUT /notifications/sync/peers/k", "POST /push/subscriptions")


def test_a_key_cannot_plant_code_that_outlives_it(client, key):
    _refused(client, key, "POST /launch-profiles", "PUT /skills/locations/1/skill-md", "PUT /mods/m/enabled",
             "POST /catalog/install", "POST /catalog/auth/email/start")


def test_a_key_cannot_write_the_owner_only_preferences(client, key, owner_jwt, monkeypatch):
    wrote: list[dict] = []

    class _Store:
        def update(self, changes: dict, expected_revision: int | None) -> dict:
            wrote.append(changes)
            raise FileNotFoundError("test store")

    monkeypatch.setattr(preferences_routes, "_store", lambda request: _Store())
    for field in ("theme_script_consent", "disabled_plugins", "desktop_terminal_app", "desktop_terminal_custom"):
        r = client.patch(f"{V1}/preferences", json={"changes": {field: None}}, headers=bearer(key))
        assert r.status_code == 403 and r.json()["detail"]["reason"] == fence.REASON, (field, r.text)
    assert wrote == []
    client.patch(f"{V1}/preferences", json={"changes": {"toast_mode": "compact"}}, headers=bearer(key))
    client.patch(f"{V1}/preferences", json={"changes": {"theme_script_consent": None}}, headers=bearer(owner_jwt))
    assert wrote == [{"toast_mode": "compact"}, {"theme_script_consent": None}]


def test_a_key_cannot_approve_or_answer_through_the_task_manager(client, key):
    for base in ("/cplugs/taskmanager", "/cplugs/huddle"):
        _refused(client, key, f"PATCH {base}/items/1", f"PATCH {base}/items/1/review-checks/c1", f"POST {base}/items/1/messages",
                 f"POST {base}/items/1/answered", f"POST {base}/items/1/cancel-question", f"POST {base}/items/1/skip",
                 f"POST {base}/items/1/messages/2/schedule", f"POST {base}/questions/9/answer")


def test_a_key_cannot_send_a_review_round_as_the_owner(client, key):
    board = "/cplugs/reviewboard/boards/b"
    _refused(client, key, f"POST {board}/rounds", f"POST {board}/rounds/r1/resend", f"POST {board}/live/send")


def test_a_key_cannot_speak_to_a_swarm_agent_as_the_owner(client, key):
    _refused(client, key, "POST /swarm/agents/1/messages")


def test_a_key_cannot_plant_a_prompt_in_a_saved_blueprint(client, key):
    _refused(client, key, "POST /blueprints", "PUT /blueprints/u1", "DELETE /blueprints/u1", "POST /blueprints/import",
             "POST /blueprints/from-layout/u1", "PUT /blueprints/settings", "POST /blueprints/u1/export")
    for method, path in (("GET", "/blueprints"), ("GET", "/blueprints/u1"), ("POST", "/blueprints/u1/launch"),
                         ("POST", "/blueprints/u1/launch/preview")):
        assert fence.fenced_family(V1 + path, method=method) is None, (method, path)


def test_a_key_cannot_plant_codex_profiles_agent_memory_or_widget_code(client, key):
    _refused(client, key, "POST /agents/codex/install", "POST /agents/codex/setup-profiles", "POST /agents/codex/update",
             "PUT /swarm/agents/1/memory/file", "POST /swarm/agents/1/memory/restore", "POST /swarm/agents/1/upload-file",
             "PATCH /swarm/facts/f1", "DELETE /swarm/facts/f1", "PUT /cplugs/devwidgetlab/drafts/x/file",
             "POST /cplugs/devwidgetlab/drafts/x/build")


def test_a_key_cannot_write_a_plugins_settings_but_can_still_turn_one_on(client, key, monkeypatch):
    from src.plugins.host import runtime

    reached: list[bool] = []

    def stop(_app: object) -> None:
        reached.append(True)
        raise RuntimeError("past the key check")

    monkeypatch.setattr(runtime, "host_for", stop)
    for plugin, change in (("reviewboard", {"settings": {"publicLinksEnabled": True}}), ("publicboard", {"enabled": True}),
                           ("nudge", {"enabled": True}), ("crate", {"secrets": {"token": "x"}})):
        r = client.put(f"{V1}/cplugs/{plugin}", json={"revision": 0, **change}, headers=bearer(key))
        assert r.status_code == 403 and r.json()["detail"]["reason"] == fence.REASON and not reached, (plugin, r.text)
    r = client.put(f"{V1}/cplugs/crate", json={"revision": 0, "enabled": True, "grants": {"app": []}}, headers=bearer(key))
    assert r.status_code != 403 and reached == [True], r.text


def _app_routes() -> list[tuple[str, str]]:
    from src.main import app

    found = [(m, path) for kind, path, route, _i in _walk(app.routes) if kind == "http" for m in route.methods]
    assert len(found) > 500
    return found


def test_a_key_still_runs_crate_export_and_import():
    crate = [(m, p) for m, p in _app_routes() if p.startswith(f"{V1}/cplugs/crate")]
    assert {f"{m} {p[len(V1):]}" for m, p in crate} >= {"POST /cplugs/crate/plan", "POST /cplugs/crate/exports",
                                                        "POST /cplugs/crate/imports", "GET /cplugs/crate/imports"}
    for method, path in [*crate, ("GET", f"{V1}/cplugs/crate"), ("PUT", f"{V1}/cplugs/crate")]:
        assert fence.fenced_family(path, method=method) is None, (method, path)


def test_a_key_still_lists_reads_starts_and_types_into_sessions():
    routes = set(_app_routes())
    for method, path in (("GET", "/sessions"), ("GET", "/sessions/list"), ("POST", "/sessions"), ("POST", "/sessions/command"),
                         ("GET", "/sessions/{session_id}/dialog"), ("GET", "/projects"), ("POST", "/pack/jobs"),
                         ("POST", "/automations"), ("GET", "/cplugs/taskmanager/items/{item_id}"),
                         ("POST", "/cplugs/taskmanager/lists/{key}/items"), ("POST", "/cplugs/huddle/lists/{key}/items")):
        assert (method, V1 + path) in routes, (method, path)
        assert fence.fenced_family(V1 + path.replace("{session_id}", "ses_1"), method=method) is None, (method, path)


def test_a_key_still_reads_what_it_may_not_change(client, key):
    assert client.get(f"{V1}/hosts", headers=bearer(key)).status_code != 403
    _refused(client, key, "POST /hosts")
    assert fence.fenced_family(f"{V1}/hosts") == "ssh computers"


def test_the_signed_in_app_is_not_fenced(client, owner_jwt):
    for method, path in (("POST", "/agent-actions/act_missing/approve"), ("GET", "/computers"), ("GET", "/config/settings"),
                         ("GET", "/federation/peers")):
        r = client.request(method, V1 + path, json={}, headers=bearer(owner_jwt))
        assert r.status_code != 403, (method, path, r.text)


def test_a_paired_computers_token_never_meets_the_fence(monkeypatch):
    seen: list[str] = []

    async def admit_peer(token: str, scope: str, also: tuple, conn: object = None) -> object:
        seen.append(scope)
        return type("P", (), {"grant": object()})()

    async def any_direction(path: str, grant: object) -> None:
        pass

    monkeypatch.setattr(peer_auth, "_authorize_peer", admit_peer)
    monkeypatch.setattr(peer_auth, "enforce_direction", any_direction)
    mini = FastAPI()

    @mini.post(f"{V1}/federation/pack/credentials", dependencies=[Depends(peer_auth.require_peer("credentials"))])
    async def receive() -> dict:
        return {"ok": True}

    token = jwt.encode({"typ": peer_token.PEER_TYP}, "not-checked-here-not-checked-here", algorithm="HS256")
    r = TestClient(mini).post(f"{V1}/federation/pack/credentials", headers=bearer(token))
    assert r.status_code == 200 and seen == ["credentials"], r.text
