
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from src.api import resume_prefix_card
from src.api.auth import create_access_token, require_auth
from src.core.launch_profiles import resume_origin, resume_refusal
from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved
from src.core.launch_profiles.resume_refusal import ResumePrefixRefused
from src.core.mcp import pending

ACTION = resume_prefix_card.ACTION


@pytest.fixture
def clock():
    return [1_000_000.0]


@pytest.fixture
def store(monkeypatch, clock):
    made = pending.PendingActions(clock=lambda: clock[0])
    monkeypatch.setattr(pending, "_store", made)
    return made


def _ask(prefix: str = "agy", *, ask: bool = True) -> dict:
    return resume_prefix_card.describe(ResumePrefixNotApproved(prefix, tmux_name="carnivore_x", ask=ask))


def _deny(store, prefix: str = "agy") -> None:
    store.deny(_ask(prefix)["approval_id"])


def test_after_a_denial_a_background_caller_raises_no_card_and_gets_the_plain_409(store):
    _deny(store)
    for _ in range(10):
        body = _ask()
        assert body["approval_id"] is None and body["code"] == "resume_prefix_not_approved"
        assert "waiting" not in body["detail"] and "approve the card" not in body["detail"]
        assert "denied" in body["detail"]
    assert store.list() == []


def test_after_a_denial_the_owners_own_click_raises_a_fresh_card(store):
    _deny(store)
    with resume_origin.as_owner():
        body = _ask()
    assert body["approval_id"] is not None and len(store.list()) == 1
    assert "approve the card" in body["detail"]


def test_a_denial_of_one_prefix_does_not_silence_another(store):
    _deny(store, "agy")
    assert _ask("agy")["approval_id"] is None
    assert _ask("opencode")["approval_id"] is not None


def test_a_withdrawn_or_expired_card_is_not_a_denial(store, clock):
    first = _ask()["approval_id"]
    assert store.withdraw(first, "the asker stopped waiting") is True
    second = _ask()["approval_id"]
    assert second is not None and second != first
    store.deny(second)
    store.get(second).status = pending.EXPIRED
    third = _ask()["approval_id"]
    assert third is not None and third != second
    store.deny(third)
    assert _ask()["approval_id"] is None
    clock[0] += pending.RESOLVED_KEEP_SECONDS + 5
    assert _ask()["approval_id"] is not None


@pytest.mark.parametrize("case", ["preview_nothing_waiting", "preview_card_waiting", "ask_card_waiting_owner", "ask_card_waiting_background",
                                  "denied_background", "denied_owner_raises_fresh", "inbox_full", "ask_owner_raises"])
def test_the_refusal_text_is_true_in_every_case(store, case):
    owner = case in ("ask_card_waiting_owner", "denied_owner_raises_fresh", "ask_owner_raises")
    if case in ("preview_card_waiting", "ask_card_waiting_owner", "ask_card_waiting_background"):
        waiting = _ask()["approval_id"]
    if case.startswith("denied"):
        _deny(store)
    if case == "inbox_full":
        for i in range(pending.MAX_PENDING_PER_CALLER):
            store.create(caller_session_id="", caller_tmux="", target_session_id="", target_tmux="", action=f"filler_{i}",
                         args_summary="filler", execute=None, args={"i": i})
    ask = case not in ("preview_nothing_waiting", "preview_card_waiting")
    with (resume_origin.as_owner() if owner else _nothing()):
        body = _ask(ask=ask)
    text = body["detail"]
    if case == "preview_nothing_waiting":
        assert body["approval_id"] is None and "no approval card is waiting" in text and "raise one" in text
    elif case == "preview_card_waiting":
        assert body["approval_id"] == waiting and "approve the card" in text and len(store.list()) == 1
    elif case in ("ask_card_waiting_owner", "ask_card_waiting_background"):
        assert body["approval_id"] == waiting and len(store.list()) == 1 and "approve the card" in text
        assert ("then try again" in text) is owner and ("the owner must wake or restart" in text) is not owner
    elif case == "denied_background":
        assert body["approval_id"] is None and "denied it recently" in text and "the owner can wake or restart" in text
        assert "yourself" not in text and "card is waiting" not in text
    elif case == "denied_owner_raises_fresh":
        assert body["approval_id"] is not None and "approve the card" in text and len(store.list()) == 1
    elif case == "inbox_full":
        assert body["approval_id"] is None and "approvals inbox is full" in text and "waiting" not in text.replace("clear a waiting item", "")
    else:
        assert body["approval_id"] is not None and "then try again" in text


@contextmanager
def _nothing():
    yield


def test_deny_then_approve_is_not_denied_and_the_latest_decision_wins(store):
    first = _ask()["approval_id"]
    store.deny(first)
    assert store.owner_denied(ACTION, {"prefix": "agy"}) is True
    with resume_origin.as_owner():
        second = _ask()["approval_id"]
    item = store.get(second)
    item.status, item.decided_at = pending.APPROVED, 2_000_000.0
    assert store.owner_denied(ACTION, {"prefix": "agy"}) is False
    assert _ask()["approval_id"] is not None


def _app_with_real_auth() -> FastAPI:
    app = FastAPI()
    app.add_middleware(resume_origin.OwnerOriginMiddleware)
    app.add_exception_handler(ResumePrefixNotApproved, resume_prefix_card.refused)
    app.add_exception_handler(ResumePrefixRefused, resume_prefix_card.refused_http)
    app.state.tasks = []

    @app.post("/sessions/x/wake", dependencies=[Depends(require_auth)])
    async def wake():
        raise ResumePrefixNotApproved("agy", tmux_name="carnivore_x", ask=True)

    @app.post("/mcp")
    async def mcp():
        raise ResumePrefixNotApproved("agy", tmux_name="carnivore_x", ask=True)

    @app.post("/start-sweeper", dependencies=[Depends(require_auth)])
    async def start():
        """A request starts a background task (a plugin turned off and on does exactly this); the task outlives the request."""
        release = asyncio.Event()
        app.state.release = release
        app.state.results = []

        async def sweep() -> None:
            await release.wait()
            for _ in range(10):
                app.state.results.append(_ask()["approval_id"])
        app.state.tasks.append(asyncio.ensure_future(sweep()))
        return {"started": True}

    return app


def _owner_headers() -> dict:
    token, _ttl = create_access_token()
    return {"Authorization": f"Bearer {token}"}


def test_only_a_request_signed_in_as_the_owner_is_marked(store, monkeypatch):
    client = TestClient(_app_with_real_auth())
    _deny(store)
    assert client.post("/sessions/x/wake", headers=_owner_headers()).json()["approval_id"] is not None
    for card in store.list():
        store.deny(card["id"])
    assert client.post("/mcp", headers=_owner_headers()).json()["approval_id"] is None
    assert client.post("/sessions/x/wake").status_code == 401
    from src.core.api_keys import gate as api_key_gate, store as api_key_store

    async def admit(_token, _request):
        return None
    monkeypatch.setattr(api_key_store, "is_api_key", lambda token: token.startswith("cak_"))
    monkeypatch.setattr(api_key_gate, "admit", admit)
    assert client.post("/sessions/x/wake", headers={"Authorization": "Bearer cak_abc"}).json()["approval_id"] is None
    from src.api import peer_auth

    async def peer(token, scope, also, conn=None):
        return SimpleNamespace(grant=SimpleNamespace(peer_install_id="p"))
    monkeypatch.setattr(peer_auth.peer_token, "is_peer_token", lambda token: token.startswith("peer_"))
    monkeypatch.setattr(peer_auth, "_authorize_peer", peer)

    async def no_direction(path, grant):
        return None
    monkeypatch.setattr(peer_auth, "enforce_direction", no_direction)
    app = _app_with_real_auth()

    @app.post("/peer-wake", dependencies=[Depends(peer_auth.require_peer_sessions)])
    async def peer_wake():
        raise ResumePrefixNotApproved("agy", tmux_name="carnivore_x", ask=True)
    assert TestClient(app).post("/peer-wake", headers={"Authorization": "Bearer peer_abc"}).json()["approval_id"] is None


def test_a_task_started_in_a_request_reads_background_once_the_request_has_ended(store):
    app = _app_with_real_auth()

    @app.post("/finish")
    async def finish():
        app.state.release.set()
        await asyncio.gather(*app.state.tasks)
        return {"results": app.state.results}

    with TestClient(app) as client:
        _deny(store)
        assert client.post("/start-sweeper", headers=_owner_headers()).json() == {"started": True}
        out = client.post("/finish").json()
    assert out["results"] == [None] * 10 and store.list() == []
    assert resume_origin.owner_click() is False
