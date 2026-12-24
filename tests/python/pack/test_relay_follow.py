
from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.account_switch import running_peers
from src.core.federation import peer_fanout
from src.core.pack.relay import adopt_active, consent as consent_mod, owner_side, target_side, targets
from src.core.pack.relay.ddl import apply_pack_relay

OWNER = "iid-owner"


@pytest.fixture()
def receiver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config = tmp_path / "config.json"
    config.write_text("{}")
    monkeypatch.setattr(adopt_active.settings, "auth_config_file", str(config), raising=False)
    monkeypatch.setattr(adopt_active, "_own_login_present", lambda provider: False)
    monkeypatch.setattr(adopt_active, "_record_path", lambda: tmp_path / "state" / "pack" / adopt_active.RECORD_NAME)
    accounts = tmp_path / "home" / ".carnivore" / "accounts"
    for key, sender in (("psyance", OWNER), ("nyedis", OWNER), ("psyance", "iid-other")):
        profile = accounts / target_side.relay_profile_name(key, sender)
        profile.mkdir(parents=True)
        (profile / ".claude.json").write_text('{"hasCompletedOnboarding": true}')
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CARNIVORE_ACCOUNTS_DIR", str(accounts))

    def pointer() -> Optional[str]:
        return json.loads(config.read_text()).get("provider_account_switch", {}).get("active_claude")

    def point(name: Optional[str]) -> None:
        data = json.loads(config.read_text())
        data.setdefault("provider_account_switch", {})["active_claude"] = name
        config.write_text(json.dumps(data))

    return SimpleNamespace(pointer=pointer, point=point, record=tmp_path / "state" / "pack" / adopt_active.RECORD_NAME)


def _copy(key: str, sender: str = OWNER) -> str:
    return target_side.relay_profile_name(key, sender)


def test_an_automatic_pick_follows_the_owners_switch_and_back(receiver):
    assert adopt_active.adopt("claude", "psyance", OWNER) is True
    assert receiver.pointer() == _copy("psyance")
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.FOLLOWED
    assert receiver.pointer() == _copy("nyedis")
    assert json.loads(receiver.record.read_text()) == {"claude": _copy("nyedis")}
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.ALREADY
    assert adopt_active.follow("claude", "psyance", OWNER) == adopt_active.FOLLOWED
    assert receiver.pointer() == _copy("psyance")


def test_nothing_selected_follows_and_a_pick_from_before_the_record_counts_as_automatic(receiver):
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.FOLLOWED
    receiver.record.unlink()
    receiver.point(_copy("psyance"))
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.FOLLOWED
    assert receiver.pointer() == _copy("nyedis")


def test_this_computers_own_pick_is_never_taken_over(receiver, monkeypatch):
    receiver.point(_copy("psyance", "iid-other"))
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.OWN_CHOICE
    assert receiver.pointer() == _copy("psyance", "iid-other")
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.OWN_CHOICE
    receiver.point(None)
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.FOLLOWED
    receiver.point(_copy("psyance"))
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.OWN_CHOICE
    assert receiver.pointer() == _copy("psyance")
    receiver.point(None)
    monkeypatch.setattr(adopt_active, "_own_login_present", lambda provider: True)
    assert adopt_active.follow("claude", "nyedis", OWNER) == adopt_active.OWN_CHOICE
    assert receiver.pointer() is None


def test_a_copy_this_computer_does_not_hold_is_not_followed(receiver):
    assert adopt_active.follow("claude", "missing", OWNER) == adopt_active.NO_COPY
    assert adopt_active.follow("claude", "nyedis", "iid-stranger") == adopt_active.NO_COPY
    assert receiver.pointer() is None


def test_sender_key_names_only_that_senders_copies():
    assert adopt_active.sender_key(_copy("claude-code-work"), "claude", OWNER) == "claude-code-work"
    assert adopt_active.sender_key(_copy("x", "iid-other"), "claude", OWNER) is None
    assert adopt_active.sender_key("claude-code-work", "claude", OWNER) is None
    assert adopt_active.sender_key(_copy("x") + "-codex", "claude", OWNER) is None


@dataclass
class _Cred:
    access_token: str
    expires_at: datetime


def test_the_owner_tells_each_capable_computer_once_per_switch(tmp_path):
    db = tmp_path / "relay.db"

    def open_db() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db))
        conn.isolation_level = None
        return conn

    when = datetime.now(timezone.utc) + timedelta(hours=8)
    expiry_ms = int(when.timestamp() * 1000)
    with open_db() as conn:
        apply_pack_relay(conn)
        for key in ("psyance", "nyedis"):
            targets.set_machines(conn, key, ["dock", "old"], OWNER)
            targets.record(conn, key, "dock", "pushed", expiry_ms, 1.0)
            targets.record(conn, key, "old", "pushed", expiry_ms, 1.0)
    calls: List[Tuple[str, str, Optional[dict]]] = []
    answer = {"outcome": "followed"}

    def peer(iid: str):
        async def post(method: str, path: str, body: Optional[dict]) -> Tuple[int, Any]:
            calls.append((iid, path, body))
            return 200, {"ok": True, **answer}
        caps = [owner_side.CAP_CREDENTIALS, owner_side.CAP_CREDENTIALS_USE]
        return post, caps + ([owner_side.CAP_CREDENTIALS_FOLLOW] if iid == "dock" else [])

    active = {"claude": "nyedis"}
    relay = owner_side.Relay(open_db=open_db, peer=peer, notify=lambda: None, self_id=OWNER,
                             candidates=lambda: ["dock", "old"], active=lambda provider: active[provider])
    cred = _Cred("fake-access-token-not-real", when)
    assert asyncio.run(relay.push_account("nyedis", cred)) == []
    assert calls == [("dock", owner_side.FOLLOW_PATH, {"provider": "claude", "account_key": "nyedis"})]
    asyncio.run(relay.push_account("nyedis", cred))
    asyncio.run(relay.push_account("psyance", cred))
    assert len(calls) == 1
    active["claude"] = "psyance"
    answer["outcome"] = "not_ready"
    asyncio.run(relay.push_account("psyance", cred))
    assert calls[-1] == ("dock", owner_side.FOLLOW_PATH, {"provider": "claude", "account_key": "psyance"})
    asyncio.run(relay.push_account("psyance", cred))
    assert len(calls) == 2
    relay._retry_at.clear()
    answer["outcome"] = "own_choice"
    asyncio.run(relay.push_account("psyance", cred))
    asyncio.run(relay.push_account("psyance", cred))
    assert len(calls) == 3 and all("access_token" not in json.dumps(c[2]) for c in calls)


def test_the_follow_route_checks_body_and_consent(receiver, monkeypatch):
    from src.api import federation_pack_credentials_routes as routes
    from src.api.peer_auth import Principal
    from src.core.pack.machines import config_state, restrictions

    state = SimpleNamespace(consent=consent_mod.Consent("all"))
    fake = SimpleNamespace(restrictions=lambda: restrictions.Restrictions(may_receive_credentials=True),
                           relay_consent=lambda: state.consent)
    monkeypatch.setattr(config_state, "_default", fake)
    monkeypatch.setattr(routes.resource_push, "notify", lambda topic: None)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[routes._require_credentials] = lambda: Principal("peer", SimpleNamespace(peer_install_id=OWNER))
    client = TestClient(app)
    url = "/api/v1/federation/pack/credentials/follow"
    assert client.post(url, json={"provider": "claude", "account_key": "nyedis", "access_token": "x"}).status_code == 422
    assert client.post(url, json={"provider": "gemini", "account_key": "nyedis"}).status_code == 422
    assert client.post(url, json={"provider": "claude", "account_key": "n" * 65}).status_code == 422
    state.consent = consent_mod.Consent("list", ("iid-owner:psyance",), ("iid-owner:psyance",))
    refused = client.post(url, json={"provider": "claude", "account_key": "nyedis"})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == owner_side.NOT_ACCEPTED
    assert receiver.pointer() is None
    state.consent = consent_mod.Consent("all")
    done = client.post(url, json={"provider": "claude", "account_key": "nyedis"})
    assert done.status_code == 200 and done.json() == {"ok": True, "outcome": "followed"}
    assert receiver.pointer() == _copy("nyedis")
    app.dependency_overrides[routes._require_credentials] = lambda: Principal("owner")
    assert client.post(url, json={"provider": "claude", "account_key": "nyedis"}).status_code == 403


def test_far_rows_are_checked_and_named_for_the_forwarded_restart():
    row = {"session_id": "ses_1", "tmux_session": "carnivore_app-25", "label": "App-Build", "status": "working",
           "provider": "claude", "account_id": _copy("claude-code-side"), "active_account_id": _copy("claude-code-work")}
    clean = running_peers.clean_row(row, "peer-abc", "Office", OWNER)
    assert clean == {"session_id": "remote:peer-abc:carnivore_app-25", "tmux_session": "remote:peer-abc:carnivore_app-25",
                     "label": "App-Build", "status": "working", "provider": "claude", "account_id": "claude-code-side",
                     "active_account_id": "claude-code-work", "host_label": "Office"}
    assert running_peers.clean_row({**row, "account_id": "their-own"}, "peer-abc", "Office", OWNER)["account_id"] == "their-own"
    assert running_peers.clean_row({**row, "tmux_session": "a:b"}, "peer-abc", "Office", OWNER) is None
    assert running_peers.clean_row({**row, "provider": "antigravity"}, "peer-abc", "Office", OWNER) is None
    assert running_peers.clean_row({**row, "account_id": "x" * 500}, "peer-abc", "Office", OWNER) is None
    assert running_peers.clean_row({**row, "label": 7}, "peer-abc", "Office", OWNER)["label"] is None
    assert running_peers.clean_row("nope", "peer-abc", "Office", OWNER) is None
    assert running_peers.clean_row(row, "local", "Me", OWNER) is None


def test_peer_rows_merge_answers_and_skip_computers_without_the_route(monkeypatch):
    row = {"tmux_session": "carnivore_x", "provider": "codex", "account_id": "a", "active_account_id": "b"}

    async def ask(path: str, open_db: Any) -> List[peer_fanout.PeerAnswer]:
        assert path == running_peers.PEER_PATH
        return [peer_fanout.PeerAnswer("peer-a", "Studio", [row] * (running_peers.MAX_ROWS_PER_PEER + 5)),
                peer_fanout.PeerAnswer("peer-b", "Old", None, reason="http_404"),
                peer_fanout.PeerAnswer("peer-c", "Odd", {"not": "a list"})]

    monkeypatch.setattr(running_peers.peer_fanout, "ask_peers", ask)
    monkeypatch.setattr(running_peers, "_self_id", lambda: None)
    rows = asyncio.run(running_peers.peer_rows(lambda: None))
    assert len(rows) == running_peers.MAX_ROWS_PER_PEER and rows[0]["host_label"] == "Studio"
