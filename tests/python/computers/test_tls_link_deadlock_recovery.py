
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.computers.link_listener import LinkListener, Member, _Conn
from src.core.computers.link_transport import TlsInitiatorTransport
from src.core.computers.member_listener import Rendezvous
from src.core.computers.mux import frames as f
from src.core.federation.peer_client import PeerUnreachable, Route
from src.core.federation.peer_link import PeerLink
from src.core.federation.peer_links import PeerLinks
from src.core.federation.grants import Grant


@pytest.mark.asyncio
async def test_tls_initiator_reset_closes_mux_before_settle(tmp_path, monkeypatch):
    rv = Rendezvous()
    short_dir = tmp_path.parents[2] / "tlsc"
    short_dir.mkdir(exist_ok=True)
    transport = TlsInitiatorTransport(
        install_id="member-iid",
        host_key="peer-main",
        rendezvous=rv,
        get_link=lambda: None,
        listener_path=str(short_dir / "l.sock"),
        make_client=lambda r: MagicMock(),
        control_dir=short_dir,
    )
    fake_session = MagicMock()
    fake_session.close = AsyncMock()
    fake_local = MagicMock()
    fake_local.close = AsyncMock()
    transport._session = fake_session
    transport._local = fake_local

    reset_fn = getattr(transport, "reset", None)
    assert callable(reset_fn), "TlsInitiatorTransport must expose reset() so PeerLink tears down zombie mux"

    settle_entered = asyncio.Event()
    session_closed_before_settle = []

    async def fake_settle():
        session_closed_before_settle.append(fake_session.close.await_count)
        settle_entered.set()
        await asyncio.Future()

    calls = 0

    class _FlakyClient:
        async def request(self, method, path, **kw):
            nonlocal calls
            calls += 1
            if calls == 1:
                resp = MagicMock(status_code=200)
                resp.json.return_value = {"install_id": "main-iid", "protocol": 1, "protocol_minor": 1, "capabilities": []}
                return resp
            raise PeerUnreachable("timeout")

        async def close(self):
            return None

    first = True

    async def fake_establish():
        nonlocal first
        if first:
            first = False
            return Route("unix", str(tmp_path / "out.sock"))
        await fake_settle()
        return Route("unix", str(tmp_path / "out.sock"))

    link = PeerLink(
        peer_install_id="main-iid",
        establish=fake_establish,
        make_client=lambda _r: _FlakyClient(),
        heartbeat=0.01,
        delay=lambda _a: 0.01,
        reset=reset_fn,
    )
    link.start()
    try:
        await asyncio.wait_for(settle_entered.wait(), timeout=2.0)
    finally:
        await link.stop()

    fake_session.close.assert_awaited_once_with(f.GO_NORMAL)
    fake_local.close.assert_awaited_once()
    assert session_closed_before_settle == [1]


@pytest.mark.asyncio
async def test_link_listener_drop_link_matches_back_path_only(tmp_path):
    hub = LinkListener(identity=MagicMock(), fed_dir=tmp_path, listener_path=str(tmp_path / "l.sock"), addresses=lambda: [])
    sess = MagicMock()
    sess.close = AsyncMock()
    member = Member(peer_install_id="peer-gpu-1", grant_id="g1", cert=MagicMock())
    hub._conns["peer-gpu-1"] = _Conn(member=member, session=sess, sha="abc", back_path="/tmp/in-new.sock")

    assert await hub.drop_link("peer-gpu-1", back_path="/tmp/in-old.sock") is False
    sess.close.assert_not_awaited()

    assert await hub.drop_link("peer-ssh", back_path="/tmp/in-old.sock") is False

    assert await hub.drop_link("peer-gpu-1", back_path="/tmp/in-new.sock") is True
    sess.close.assert_awaited_once_with(f.GO_NORMAL)


@pytest.mark.asyncio
async def test_peer_links_acceptor_reset_fires_with_back_path_on_heartbeat_loss(tmp_path, monkeypatch):
    from src.core.federation import peer_hosts, peer_links as peer_links_mod

    monkeypatch.setattr(peer_hosts, "upsert", lambda *a, **kw: None)
    monkeypatch.setattr(peer_hosts, "set_state", lambda *a, **kw: None)
    real_peer_link = peer_links_mod.PeerLink
    monkeypatch.setattr(
        peer_links_mod, "PeerLink",
        lambda *a, **kw: real_peer_link(*a, **{**kw, "heartbeat": 0.01}),
    )

    links = PeerLinks(open_db=lambda: MagicMock(), listener_path=str(tmp_path / "l.sock"))
    dropped = []
    drop_event = asyncio.Event()

    async def fake_acceptor_reset(iid, back_path):
        dropped.append((iid, back_path))
        drop_event.set()

    links.acceptor_reset = fake_acceptor_reset

    calls = 0

    class _FlakyClient:
        async def request(self, method, path, **kw):
            nonlocal calls
            calls += 1
            if calls == 1:
                resp = MagicMock(status_code=200)
                resp.json.return_value = {"install_id": "gpu-peer", "protocol": 1, "protocol_minor": 1, "capabilities": []}
                return resp
            raise PeerUnreachable("timeout")

        async def close(self):
            return None

    async def fake_client_factory(*a, **kw):
        return lambda _r: _FlakyClient()

    links._client_factory = fake_client_factory  # type: ignore[assignment]
    grant = Grant(
        grant_id="g-local",
        peer_install_id="gpu-peer",
        label="gpu-1",
        public_key="pub",
        scopes=("sessions",),
        created_at="2026-12-22T00:00:00Z",
        remote_grant_id="g-remote",
        fid="fid123",
        last_seen_at=None,
        revoked_at=None,
    )
    try:
        await links.accept_route(grant, ("unix", "/tmp/in-g-local-1234.sock", "peer"))
        await asyncio.wait_for(drop_event.wait(), timeout=2.0)
    finally:
        await links.remove("gpu-peer")

    assert dropped == [("gpu-peer", "/tmp/in-g-local-1234.sock")]
