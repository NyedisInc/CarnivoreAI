
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from src.core.federation import peer_client, peer_http, peer_listener, peer_prove
from src.core.federation.peer_client import PeerClient, PeerUnreachable, Route
from src.core.federation.peer_link import PeerLink
from src.core.hosts import ssh_exec, ssh_master
from src.core.hosts.ssh_exec import ExecResult, SshDestination
from src.core.hosts.ssh_master import SshMaster
from src.core.relay_identity.device_key import b64url, unb64url

IID = "peer-alpha-install-id"
PRIV = Ed25519PrivateKey.generate()
PUB = b64url(PRIV.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


async def _start_unix_peer(sock_path: str, *, delay: float = 0.0, close_after_one: bool = False):
    state = {"accepts": 0, "active": 0, "peak_active": 0, "requests": 0, "writers": []}

    async def handle(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        state["accepts"] += 1
        state["active"] += 1
        state["peak_active"] = max(state["peak_active"], state["active"])
        state["writers"].append(w)
        try:
            while True:
                head = (await r.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
                hdrs = {ln.split(":", 1)[0].lower(): ln.split(":", 1)[1].strip() for ln in head[1:] if ":" in ln}
                body = await r.readexactly(int(hdrs.get("content-length", "0")))
                path = head[0].split()[1]
                state["requests"] += 1
                if delay:
                    await asyncio.sleep(delay)
                if path.endswith("/prove"):
                    nonce = unb64url(json.loads(body)["nonce"], 16)
                    out = {"install_id": IID, "signature": b64url(PRIV.sign(peer_prove.prove_message(nonce, IID, "")))}
                elif path.endswith("/token"):
                    out = {"token": "PEER-TOK", "expires_in": 900, "install_id": IID}
                else:
                    out = {"install_id": IID, "protocol": 1, "n": state["requests"]}
                raw = json.dumps(out).encode()
                conn_hdr = "close" if close_after_one else "keep-alive"
                w.write(
                    f"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\nconnection: {conn_hdr}\r\ncontent-length: {len(raw)}\r\n\r\n".encode()
                    + raw
                )
                await w.drain()
                if close_after_one or hdrs.get("connection", "").lower() == "close":
                    return
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.CancelledError):
            pass
        finally:
            state["active"] -= 1
            w.close()

    server = await asyncio.start_unix_server(handle, path=sock_path)
    return server, state


@pytest.mark.asyncio
async def test_unix_peer_reuses_single_persistent_connection_across_prove_mint_and_polls() -> None:
    with tempfile.TemporaryDirectory(prefix="pc-", dir="/tmp") as td:
        sock = os.path.join(td, "out.sock")
        server, state = await _start_unix_peer(sock)
        client = PeerClient(Route("unix", sock), grant_id="g1", peer_install_id=IID,
                            sign=lambda _m: "sig", peer_public_key=PUB)
        try:
            for _ in range(25):
                reply = await client.request("GET", "/federation/hello")
                assert reply.status_code == 200
            stats = client.pool_stats()
            assert state["accepts"] == 1
            assert state["requests"] == 27
            assert stats["opens"] == 1
            assert stats["reuses"] == 26
            assert stats["idle"] == 1
        finally:
            await client.close()
            server.close()
            await server.wait_closed()


@pytest.mark.asyncio
async def test_stale_server_closed_idle_connection_retries_transparently_once() -> None:
    with tempfile.TemporaryDirectory(prefix="pc-", dir="/tmp") as td:
        sock = os.path.join(td, "out.sock")
        server, state = await _start_unix_peer(sock)
        client = PeerClient(Route("unix", sock), grant_id="g1", peer_install_id=IID,
                            sign=lambda _m: "sig", peer_public_key=PUB)
        try:
            assert (await client.request("GET", "/federation/hello")).status_code == 200
            assert state["accepts"] == 1
            for w in list(state["writers"]):
                w.close()
            await asyncio.sleep(0.05)
            reply = await client.request("GET", "/federation/hello")
            assert reply.status_code == 200
            assert state["accepts"] == 2
        finally:
            await client.close()
            server.close()
            await server.wait_closed()


@pytest.mark.asyncio
async def test_max_concurrent_channels_caps_parallel_tunnel_connections() -> None:
    with tempfile.TemporaryDirectory(prefix="pc-", dir="/tmp") as td:
        sock = os.path.join(td, "out.sock")
        server, state = await _start_unix_peer(sock, delay=0.05)
        client = PeerClient(Route("unix", sock), grant_id="g1", peer_install_id=IID,
                            sign=lambda _m: "sig", max_connections=3)
        try:
            assert (await client.request("GET", "/federation/hello")).status_code == 200
            replies = await asyncio.gather(*(client.request("GET", "/federation/hello") for _ in range(12)))
            assert all(r.status_code == 200 for r in replies)
            assert state["peak_active"] <= 3
            assert state["accepts"] <= 3
        finally:
            await client.close()
            server.close()
            await server.wait_closed()


@pytest.mark.asyncio
async def test_high_connection_churn_emits_rate_limited_warning(monkeypatch) -> None:
    warnings: list[tuple[str, dict]] = []
    monkeypatch.setattr(peer_client.logger, "warning", lambda event, **kw: warnings.append((event, kw)))
    now = [1000.0]

    with tempfile.TemporaryDirectory(prefix="pc-", dir="/tmp") as td:
        sock = os.path.join(td, "out.sock")
        server, state = await _start_unix_peer(sock, close_after_one=True)
        client = PeerClient(Route("unix", sock), grant_id="g1", peer_install_id=IID,
                            sign=lambda _m: "sig", clock=lambda: now[0], churn_warn_threshold=4)
        try:
            for _ in range(6):
                assert (await client.request("GET", "/federation/hello")).status_code == 200
            churn_events = [w for w in warnings if w[0] == "peer_client_high_connection_churn"]
            assert len(churn_events) == 1
            assert churn_events[0][1]["opens_60s"] >= 4
            assert client.pool_stats()["opens_in_window"] == state["accepts"]
        finally:
            await client.close()
            server.close()
            await server.wait_closed()


@pytest.mark.asyncio
async def test_peer_link_closes_client_and_resets_transport_on_drop() -> None:
    closed = []
    resets = []
    established = 0
    dropped_once = asyncio.Event()

    class _FakeClient:
        def __init__(self, idx: int) -> None:
            self.idx = idx
            self.calls = 0

        async def request(self, _method: str, _path: str, **_kw):
            self.calls += 1
            if self.idx == 1 and self.calls >= 2:
                raise PeerUnreachable("tunnel broke", hard=True)
            return peer_http.Reply(200, {"content-length": "38"}, json.dumps({"install_id": IID, "protocol": 1}).encode())

        async def close(self) -> None:
            closed.append(self.idx)

    async def establish() -> Route:
        nonlocal established
        established += 1
        return Route("unix", f"/tmp/fake-{established}.sock")

    async def reset() -> None:
        resets.append(established)
        dropped_once.set()

    link = PeerLink(
        peer_install_id=IID,
        establish=establish,
        make_client=lambda _r: _FakeClient(established),
        heartbeat=0.02,
        delay=lambda _a: 0.02,
        reset=reset,
    )
    link.start()
    try:
        await asyncio.wait_for(dropped_once.wait(), timeout=2.0)
        await asyncio.sleep(0.05)
    finally:
        await link.stop()

    assert 1 in closed
    assert resets and resets[0] == 1


@pytest.mark.asyncio
async def test_ssh_master_kills_lingering_orphan_and_strays_on_clear_control_path(monkeypatch) -> None:
    with tempfile.TemporaryDirectory(prefix="sm-", dir="/tmp") as td:
        cp = str(Path(td) / "host-a-12345678-0")
        Path(cp).write_text("", encoding="utf-8")

        master = SshMaster("host-a", SshDestination("host-a"), cp)
        killed: list[int] = []

        monkeypatch.setattr(master, "_check_pid", AsyncMock(return_value=42424))
        monkeypatch.setattr(ssh_exec, "run_process", AsyncMock(return_value=ExecResult(0, b"", b"")))

        async def fake_terminate(pid: int) -> None:
            killed.append(pid)

        monkeypatch.setattr(master, "_terminate_pid", fake_terminate)

        class _FakePs:
            async def communicate(self):
                out = (
                    f" 55555 /usr/bin/ssh /usr/bin/ssh -o ControlPath={cp} -N -- host-a\n"
                    f" 66666 /usr/bin/ssh /usr/bin/ssh -o ControlPath={cp}-other -N -- host-a\n"
                    f" 77777 /bin/cat cat ControlPath={cp}\n"
                ).encode()
                return out, b""

        monkeypatch.setattr(ssh_master.asyncio, "create_subprocess_exec", AsyncMock(return_value=_FakePs()))
        monkeypatch.setattr(ssh_master.asyncio, "sleep", AsyncMock())

        await master._clear_control_path()

        assert 42424 in killed
        assert 55555 in killed
        assert 66666 not in killed
        assert 77777 not in killed
        assert not os.path.lexists(cp)


def test_peer_listeners_keep_alive_exceeds_heartbeat() -> None:
    assert peer_http.PEER_KEEP_ALIVE_SECONDS >= 60
    listener = peer_listener.PeerListener(object(), "/tmp/fake.sock")
    assert listener._server.config.timeout_keep_alive == peer_http.PEER_KEEP_ALIVE_SECONDS
