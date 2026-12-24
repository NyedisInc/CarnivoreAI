
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import session_dialog_routes
from src.api.peer_auth import require_peer_sessions
from src.core.approvals import dialog_gate
from src.core.argent import pair_sync, settings as argent_settings
from src.core.argent.pair_credential import CredentialBody, PairRefused, receive
from src.core.argent.store import ArgentStore
from src.core.argent.token_store import TokenStore
from src.core.federation.peer_client import PeerUnreachable
from src.core.mcp import beast_mode
from tests.argent.test_argent_pair_sync import Keychain
from tests.python.beast_mode.grid import arm as arm_beast
from tests.python.mcp.test_mcp_endpoint import _call
from tests.python.mcp.test_mcp_federation import env, peer  # noqa: F401
from tests.python.mcp.test_mcp_write import _text
from tests.python.pack import test_takeover as takeover

DIALOG_PATH = ("GET", "/sessions/carnivore_api/dialog")
SCREENS = Path(__file__).resolve().parents[2] / "fixtures"
REST = "all done\n" + "─" * 40 + "\n❯ \n" + "─" * 40 + "\n"
INTERRUPT = ("POST", "/sessions/carnivore_api/interrupt")


def _dialog(kind: str = "permission", startup_kind: str | None = None, fingerprint: str = "a" * 64) -> dict:
    rows = [{"label": label, "role": "option", "checked": None, "description": ""} for label in ("Yes", "No")]
    return {"family": "claude", "kind": kind, "question": "go?", "body": "", "options": ["Yes", "No"], "rows": rows, "cursor": 0,
            "multi_select": False, "has_other": False, "fingerprint": fingerprint, "tabs": [], "startup_kind": startup_kind}


TRUST = _dialog("folder_trust", "trust")


@pytest.fixture()
def beast(peer, monkeypatch):  # noqa: F811
    arm_beast(monkeypatch, lambda: True, {})
    peer.fake.answers[DIALOG_PATH] = (200, {"dialog": None})
    return peer


def _keys(peer: SimpleNamespace, keys: tuple = ("Enter",)) -> dict:
    return _call(peer.http, peer.mgr, "session_send_keys", {"target": peer.wire, "keys": list(keys)})


def _pressed(peer: SimpleNamespace) -> list:
    return [frame for frame in peer.sent if isinstance(frame, bytes)]


def _asks(peer: SimpleNamespace, status: str) -> None:
    peer.info.activity_status = status


def test_armed_beast_presses_nothing_on_a_paired_startup_screen_and_the_owner_still_can(beast):
    _asks(beast, "question")
    beast.fake.answers[DIALOG_PATH] = (200, {"dialog": TRUST})
    held = json.loads(_text(_keys(beast)))
    assert held["status"] == "pending" and _pressed(beast) == []
    assert asyncio.run(beast_mode.approve_pending()) == 0, "arming never presses it either"
    assert beast.http.post(f"/api/v1/agent-actions/{held['id']}/approve").status_code == 200
    assert _pressed(beast) == [b"\r"], "the owner's approve runs the held keys on the dialog it was asked for"


@pytest.mark.parametrize("answer", [(200, {"ok": True}), PeerUnreachable("gone"), (500, {})], ids=["older_app", "unreachable", "error"])
def test_a_paired_dialog_that_cannot_be_read_is_treated_as_open(beast, answer):
    beast.fake.answers[DIALOG_PATH] = answer
    assert json.loads(_text(_keys(beast)))["status"] == "pending" and _pressed(beast) == []


@pytest.mark.parametrize("family", ["claude", "codex", None])
def test_a_paired_agent_that_reads_unknown_is_treated_as_open(beast, family):
    beast.info.agent_family, beast.info.startup_gate = family, "ready"
    _asks(beast, "unknown")
    assert json.loads(_text(_keys(beast)))["status"] == "pending" and _pressed(beast) == []
    held = json.loads(_text(_call(beast.http, beast.mgr, "session_interrupt", {"target": beast.wire})))
    assert held["status"] == "pending" and not [c for c in beast.fake.calls if c[:2] == INTERRUPT]


def test_a_paired_shell_that_reads_unknown_still_takes_keys_without_a_card(beast):
    beast.info.agent_family, beast.info.startup_gate = "shell", "ready"
    _asks(beast, "unknown")
    assert json.loads(_text(_keys(beast))) == {"sent_bytes": 1} and _pressed(beast) == [b"\r"]


@pytest.fixture()
def linked(beast, monkeypatch):
    screen, captures = {"text": REST}, []

    async def capture(_manager, tmux_name):
        captures.append(tmux_name)
        return screen["text"]

    async def its_row(session_id=None):
        return SimpleNamespace(session=SimpleNamespace(id=session_id), tmux_session="carnivore_api", activity_status=screen.get("status", "idle"),
                               startup_gate="ready", agent_family="claude", agent_type="claude")

    monkeypatch.setattr(dialog_gate, "_default_capture", capture)
    app = FastAPI()
    app.include_router(session_dialog_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_peer_sessions] = lambda: None
    app.state.session_manager = SimpleNamespace(get_session_info=its_row, is_remote_session_id=lambda _sid: False)
    over_there, real = TestClient(app), beast.fake.request

    async def request(method, path, **kwargs):
        if (method, path.split("?")[0]) == DIALOG_PATH:
            answer = await asyncio.to_thread(over_there.get, f"/api/v1{path}")
            beast.fake.answers[DIALOG_PATH] = (answer.status_code, answer.json())
        return await real(method, path, **kwargs)

    monkeypatch.setattr(beast.fake, "request", request)
    beast.info.agent_family, beast.info.startup_gate = "claude", "ready"
    beast.screen, beast.captures, beast.over_there = screen, captures, over_there
    return beast


@pytest.mark.parametrize("name", ["startup_screens/trust_folder.txt", "startup_screens/held-always-100x44.txt", None], ids=["trust", "owner_screen", "unreadable"])
def test_a_linked_computer_looks_at_its_pane_now_when_its_watcher_saw_nothing(linked, name):
    linked.screen["text"] = (SCREENS / name).read_text() if name else None
    assert linked.over_there.get("/api/v1/sessions/carnivore_api/dialog").json()["dialog"] is None and linked.captures == []
    assert json.loads(_text(_keys(linked)))["status"] == "pending" and _pressed(linked) == []
    held = json.loads(_text(_call(linked.http, linked.mgr, "session_interrupt", {"target": linked.wire})))
    assert held["status"] == "pending" and not [c for c in linked.fake.calls if c[:2] == INTERRUPT]


@pytest.mark.parametrize("status", ["idle", "working", "unknown"])
def test_ordinary_keys_to_a_linked_agent_go_without_a_card(linked, status):
    linked.info.activity_status = linked.screen["status"] = status
    assert json.loads(_text(_keys(linked))) == {"sent_bytes": 1} and _pressed(linked) == [b"\r"]
    _call(linked.http, linked.mgr, "session_interrupt", {"target": linked.wire})
    assert [c[:2] for c in linked.fake.calls if c[:2] == INTERRUPT] == [INTERRUPT]


def test_beast_presses_a_plain_yes_on_a_linked_computers_screen(linked):
    linked.screen["text"] = (SCREENS / "approvals/claude_341/2.1.340-bash-100.txt").read_text()
    assert json.loads(_text(_keys(linked))) == {"sent_bytes": 1} and _pressed(linked) == [b"\r"]
    assert json.loads(_text(_keys(linked, ("Down",))))["status"] == "pending"


@pytest.mark.parametrize("keys", [("Down",), ("Escape",)])
def test_beast_covers_a_paired_dialog_only_as_a_plain_answer(beast, keys):
    _asks(beast, "question")
    beast.fake.answers[DIALOG_PATH] = (200, {"dialog": _dialog()})
    assert json.loads(_text(_keys(beast, keys)))["status"] == "pending" and _pressed(beast) == []


def test_beast_presses_a_plain_yes_and_keys_at_rest_or_at_work_go_without_a_card(beast):
    for status in ("idle", "working"):
        _asks(beast, status)
        assert json.loads(_text(_keys(beast))) == {"sent_bytes": 1}
    _asks(beast, "question")
    beast.fake.answers[DIALOG_PATH] = (200, {"dialog": _dialog()})
    assert json.loads(_text(_keys(beast))) == {"sent_bytes": 1} and _pressed(beast) == [b"\r"] * 3


def test_a_dialog_that_opens_between_the_two_reads_stops_the_keys(beast, monkeypatch):
    real, reads = beast.fake.request, []

    async def request(method, path, **kwargs):
        if (method, path.split("?")[0]) == DIALOG_PATH:
            beast.fake.answers[DIALOG_PATH] = (200, {"dialog": TRUST if reads else None})
            reads.append(path)
        return await real(method, path, **kwargs)

    monkeypatch.setattr(beast.fake, "request", request)
    body = _keys(beast)
    assert body["isError"] is True and "nothing was sent" in _text(body) and len(reads) == 2 and _pressed(beast) == []


def test_interrupt_leaves_a_paired_dialog_alone_and_still_stops_a_working_agent(beast):
    _asks(beast, "question")
    beast.fake.answers[DIALOG_PATH] = (200, {"dialog": TRUST})
    held = json.loads(_text(_call(beast.http, beast.mgr, "session_interrupt", {"target": beast.wire})))
    assert held["status"] == "pending" and not [c for c in beast.fake.calls if c[:2] == INTERRUPT]
    _asks(beast, "working")
    beast.fake.answers[DIALOG_PATH] = (200, {"dialog": None})
    _call(beast.http, beast.mgr, "session_interrupt", {"target": beast.wire})
    assert [c[:2] for c in beast.fake.calls if c[:2] == INTERRUPT] == [INTERRUPT]



CA = "-----BEGIN CERTIFICATE-----\n" + "QUJD" * 12 + "\n-----END CERTIFICATE-----\n"
OTHER_CA = CA.replace("QUJD", "REVG")


@pytest.fixture()
def argent(tmp_path: Path):
    state, config, now = tmp_path / "state", tmp_path / "config.json", [1_900_000_000.0]
    state.mkdir()
    config.write_text(json.dumps({"argent": {}}))
    store, tokens = ArgentStore(state, clock=lambda: now[0]), TokenStore(Keychain())

    def push(sender: str, tenant: str = "ten_1", ca: str | None = CA, alpha: str = "alpha") -> None:
        body = CredentialBody(tenant_id=tenant, access_token="t" * 40, expires_at=int((now[0] + 3600) * 1000), ca_pem=ca)
        receive(sender, body, store=store, tokens=tokens, state_dir=state, config_path=config, now=now[0], alpha=alpha)

    return SimpleNamespace(push=push, store=store, tokens=tokens, now=now, ca_path=lambda: argent_settings.read(config).ca_path)


def test_another_member_cannot_change_the_argent_certificate_or_tenant(argent):
    argent.push("owner")
    held = argent.ca_path()
    argent.now[0] += 7200
    with pytest.raises(PairRefused) as refused:
        argent.push("member", "ten_other")
    assert refused.value.code == "tenant_change" and argent.store.get_login()["tenant_id"] == "ten_1"
    assert argent.store.relay_refusal() == "tenant"
    argent.push("owner")
    argent.now[0] += 7200
    argent.push("member")
    assert argent.store.relay_refusal() == ""
    argent.now[0] += 7200
    with structlog.testing.capture_logs() as logs:
        argent.push("member", ca=OTHER_CA)
        argent.push("member", ca=OTHER_CA)
    assert argent.ca_path() == held and argent.store.login_source() == "relay:member"
    assert argent.store.relay_refusal() == "certificate"
    assert [e["event"] for e in logs].count("argent_pair_credential_part_refused") == 1
    with pytest.raises(PairRefused):
        argent.push("member", "ten_other")


def test_the_first_giver_the_same_giver_and_the_alpha_still_bring_both(argent):
    argent.push("owner")
    first = argent.ca_path()
    assert first and argent.store.login_giver() == "owner"
    argent.push("owner", "ten_2")
    argent.now[0] += 7200
    argent.push("alpha", "ten_3")
    assert argent.ca_path() != first and argent.store.get_login()["tenant_id"] == "ten_3" and argent.store.relay_refusal() == ""
    argent.store.clear_login()
    argent.push("member", "ten_4")
    assert argent.store.get_login()["tenant_id"] == "ten_4" and argent.store.login_giver() == "member"


def test_a_computer_that_took_the_alpha_role_over_earns_nothing_until_the_owner_confirms(argent, tmp_path, monkeypatch):
    pack = takeover._world(tmp_path / "pack", order=("a", "c", "b"), eligible=("b", "c"))
    me = pack["b"]
    monkeypatch.setattr("src.core.pack.machines.runtime.wiring", lambda: SimpleNamespace(runtime=me, peers=list))
    monkeypatch.setattr("src.core.argent.runtime.get_runtime", lambda: SimpleNamespace(store=argent.store, tokens=argent.tokens))
    monkeypatch.setattr(argent_settings, "_listeners", [])
    monkeypatch.setattr(pair_sync, "PAIR", None)

    async def wired() -> pair_sync.PairSync:
        return pair_sync.start(lambda: None)

    alpha = asyncio.run(wired())._alpha
    assert alpha() == takeover.A
    pack["c"].custody.claim()
    me.custody.standing = takeover._standing
    assert takeover._offer(pack, "b", "c", takeover._payload(pack, "c")) and takeover._master(pack, "b") == takeover.C and me.custody.interim()

    argent.push("owner")
    held = argent.ca_path()
    argent.now[0] += 7200
    with pytest.raises(PairRefused) as refused:
        argent.push(takeover.C, "ten_evil", OTHER_CA, alpha=alpha())
    assert refused.value.code == "tenant_change" and argent.store.get_login()["tenant_id"] == "ten_1"
    argent.push(takeover.C, ca=OTHER_CA, alpha=alpha())
    assert argent.ca_path() == held and argent.store.relay_refusal() == "certificate"

    assert me.custody.confirm_local()
    argent.push(takeover.C, "ten_2", OTHER_CA, alpha=alpha())
    assert argent.ca_path() != held and argent.store.get_login()["tenant_id"] == "ten_2"
