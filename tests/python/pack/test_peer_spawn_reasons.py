
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.core.crosstalk import spawn_peer_folder as pf
from src.core.mcp import federated


def _answer(code: str, status: int = 409) -> SimpleNamespace:
    return SimpleNamespace(status_code=status, json=lambda: {"detail": {"code": code}})


def test_the_refusal_names_the_computer_and_the_folder_and_never_raw_text() -> None:
    reason = pf.refusal_reason("host-b", _answer("working_dir_missing"), 409, "/Users/demo/work/cloudecode")
    assert isinstance(reason, pf.SpawnReason) and "host-b has no folder at /Users/demo/work/cloudecode" in str(reason)
    assert pf.missing_folder(_answer("working_dir is not an existing directory"))
    assert "/Users" not in str(pf.refusal_reason("host-b", _answer("/Users/x/secret path"), 409, "/w"))
    assert "invalid_effort" in str(pf.refusal_reason("host-b", _answer("invalid_effort"), 409, "/w"))


def test_a_peer_is_found_by_label_host_key_bare_key_or_install_id(monkeypatch) -> None:
    peer = SimpleNamespace(key="peer-hostb01", label="host-b", peer_install_id="IID-1")
    monkeypatch.setattr("src.core.federation.peer_hosts.list_peers", lambda conn, include_mesh=True: [peer])
    monkeypatch.setattr("src.api.peer_auth.open_db", lambda: SimpleNamespace(close=lambda: None))
    for name in ("host-b", "HOST-B", "peer-hostb01", "hostb01", "iid-1"):
        assert asyncio.run(federated.find_peer(name)) is peer
    with pytest.raises(pf.SpawnReason, match="no paired computer"):
        asyncio.run(federated.find_peer("nope"))


def test_a_carried_projects_folder_maps_to_the_replica_folder(monkeypatch, tmp_path) -> None:
    import sqlite3

    def fresh(_settings):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE projects (uid TEXT, root TEXT)")
        conn.execute("INSERT INTO projects VALUES ('u1', '/Users/demo/dev/app')")
        return conn

    monkeypatch.setattr("src.api.projects_service.open_db_or_503", fresh)
    monkeypatch.setattr("src.core.pack.identity.replicas.list_replicas", lambda _c, uid: [
        {"install_id": "IID-1", "state": "active", "root": "/Users/demo/carnivore-projects/app"}] if uid == "u1" else [])
    assert pf.replica_folder("/Users/demo/dev/app/src", "IID-1") == "/Users/demo/carnivore-projects/app/src"
    assert pf.replica_folder("/Users/demo/dev/app", "IID-2") is None
    assert pf.replica_folder("/Users/demo/dev/other", "IID-1") is None


def test_an_older_peer_that_stops_claude_at_high_is_named_as_older() -> None:
    reason = str(pf.refusal_reason("host-b", _answer("invalid_effort"), 409, "/w"))
    assert reason.startswith("host-b refused the spawn: invalid_effort") and "older" in reason


def test_the_spawn_route_tells_the_agent_carnivores_own_reason_beside_the_fixed_sentence(monkeypatch) -> None:
    from fastapi import HTTPException

    from src.api import agent_spawn_routes as routes
    from src.core.mcp.common import ToolError

    def refusal(text: str) -> dict:
        async def refuse(*_a, **_k):
            raise ToolError(text)

        monkeypatch.setattr(routes.spawn, "spawn", refuse)
        with pytest.raises(HTTPException) as caught:
            asyncio.run(routes.spawn_for_caller(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_manager=None))), None,
                                                SimpleNamespace(session_id="ses_a")))
        assert caught.value.status_code == 409 and caught.value.detail["code"] == "spawn_refused"
        return caught.value.detail

    plain = refusal("this agent already runs 5 sessions; close one first")
    assert plain["reason"] == "this agent already runs 5 sessions; close one first"
    assert "could not be started" in plain["detail"]
    token = "gh" + "p_" + "a1B2" * 9
    for raw, shown in (("worktree refused: '/Users/demo/work/x' exists", "worktree refused (a path was left out)"),
                       ("/Users/demo/work/x is not a folder", None), ("  \n ", None), ("two\nlines", "two lines")):
        assert refusal(raw).get("reason") == shown, raw
    assert token not in refusal(f"the CLI said {token} is bad")["reason"]
    assert len(refusal("word " * 400)["reason"]) <= pf.REASON_LIMIT
