
from __future__ import annotations

import asyncio
import socket
from unittest.mock import patch

import pytest

from src.core import local_servers as ls_module
from src.core.local_servers import LocalServersTracker
from src.utils.patterns import (
    PatternDetector,
    extract_port,
    is_valid_dev_port,
    port_is_listening,
)




def test_extract_port_rejects_tui_status_noise():
    assert extract_port("running ✦ 15.3k tokens · 31% context left") is None


def test_extract_port_rejects_percent_and_kilo_shapes():
    assert extract_port("Build 31% complete") is None
    assert extract_port("Bundle size 15.3k") is None


def test_extract_port_vite_localhost_url():
    assert extract_port("  Local:   http://localhost:5173/") == 5173


def test_extract_port_node_listening_on_port():
    assert extract_port("Listening on port 3000") == 3000


def test_extract_port_flask_running_on_url():
    assert extract_port("Running on http://0.0.0.0:8000") == 8000


def test_extract_port_generic_https_url():
    assert extract_port("Server reachable at https://example.dev:8443/") == 8443


def test_extract_port_ipv4_loopback_in_url():
    assert extract_port("Now serving http://127.0.0.1:4200") == 4200


def test_extract_port_ipv6_localhost():
    assert extract_port("Server: http://[::1]:9090/") == 9090


def test_extract_port_serving_at_port():
    assert extract_port("Serving at port 7000") == 7000


def test_extract_port_bound_on_port():
    assert extract_port("bound on 5500") == 5500


def test_extract_port_is_validated_through_dev_port_gate():
    assert extract_port("Local: http://localhost:80/") is None
    assert extract_port("Listening on port 22") is None


def test_is_valid_dev_port_boundaries():
    assert is_valid_dev_port(80) is False
    assert is_valid_dev_port(1023) is False
    assert is_valid_dev_port(1024) is True
    assert is_valid_dev_port(8080) is True
    assert is_valid_dev_port(65535) is True
    assert is_valid_dev_port(65536) is False
    assert is_valid_dev_port(0) is False
    assert is_valid_dev_port(-1) is False
    assert is_valid_dev_port("not-an-int") is False  # type: ignore[arg-type]


def test_pattern_detector_listening_on_port_does_not_match_running_tui():
    detector = PatternDetector()
    matches = detector.detect_patterns("running ✦ 15.3k tokens · 31% context left")
    assert all(m.pattern_name != "listening_on_port" for m in matches)


def test_port_is_listening_negative_when_nothing_bound():
    for candidate in (65111, 64777, 63555):
        if not port_is_listening(candidate, timeout_ms=50):
            return
    pytest.skip("Could not find a free port to probe — environment too crowded")


def test_port_is_listening_sees_a_server_on_ipv6_loopback_only():
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as server:
        try:
            server.bind(("::1", 0))
        except OSError:
            pytest.skip("no ::1 on this computer")
        server.listen(1)
        assert port_is_listening(server.getsockname()[1]) is True




@pytest.fixture
def tracker():
    return LocalServersTracker()


@pytest.mark.asyncio
async def test_record_skips_invalid_port(tracker):
    with patch.object(ls_module, "port_is_listening", return_value=True):
        result = await tracker.record("session-a", 80)
    assert result is None
    assert tracker.list_for_session("session-a") == []


@pytest.mark.asyncio
async def test_record_skips_when_listener_absent(tracker):
    with patch.object(ls_module, "port_is_listening", return_value=False):
        result = await tracker.record("session-a", 5173)
    assert result is None
    assert tracker.list_for_session("session-a") == []


@pytest.mark.asyncio
async def test_record_adds_when_listener_present(tracker):
    queue = tracker.subscribe()
    with patch.object(ls_module, "port_is_listening", return_value=True):
        result = await tracker.record("session-a", 5173)

    assert result is not None
    assert result.port == 5173
    assert result.url.startswith("http://")
    entries = tracker.list_for_session("session-a")
    assert len(entries) == 1
    assert entries[0].port == 5173

    raw = queue.get_nowait()
    assert '"local_server_detected"' in raw
    assert '"port": 5173' in raw


@pytest.mark.asyncio
async def test_record_is_idempotent(tracker):
    queue = tracker.subscribe()
    with patch.object(ls_module, "port_is_listening", return_value=True):
        await tracker.record("session-a", 5173)
        await tracker.record("session-a", 5173)
    queue.get_nowait()
    with pytest.raises(asyncio.QueueEmpty):
        queue.get_nowait()


@pytest.mark.asyncio
async def test_clear_session_wipes_state_and_emits_lost(tracker):
    queue = tracker.subscribe()
    with patch.object(ls_module, "port_is_listening", return_value=True):
        await tracker.record("session-a", 5173)
        await tracker.record("session-a", 3000)
    queue.get_nowait()
    queue.get_nowait()

    await tracker.clear_session("session-a")

    assert tracker.list_for_session("session-a") == []
    msg1 = queue.get_nowait()
    msg2 = queue.get_nowait()
    assert '"local_server_lost"' in msg1
    assert '"local_server_lost"' in msg2


@pytest.mark.asyncio
async def test_forget_returns_false_when_entry_missing(tracker):
    assert await tracker.forget("nope", 1234) is False


@pytest.mark.asyncio
async def test_janitor_sweeps_dead_entries():
    with patch.object(ls_module, "JANITOR_INTERVAL_SECONDS", 0.1):
        tracker = LocalServersTracker()
        queue = tracker.subscribe()
        probe_returns = iter([True, False, False, False])

        def probe(port, timeout_ms=250):
            try:
                return next(probe_returns)
            except StopIteration:
                return False

        with patch.object(ls_module, "port_is_listening", side_effect=probe):
            await tracker.record("session-a", 5173)
            assert tracker.list_for_session("session-a")
            queue.get_nowait()

            await tracker.start()
            await asyncio.sleep(0.4)
            await tracker.stop()

    assert tracker.list_for_session("session-a") == []


@pytest.mark.asyncio
async def test_snapshot_returns_per_session_map(tracker):
    with patch.object(ls_module, "port_is_listening", return_value=True):
        await tracker.record("session-a", 5173)
        await tracker.record("session-b", 3000)
    snap = tracker.snapshot()
    assert set(snap.keys()) == {"session-a", "session-b"}
    assert snap["session-a"][0].port == 5173
    assert snap["session-b"][0].port == 3000


def test_for_manager_uses_the_managers_live_socket() -> None:
    from types import SimpleNamespace

    from src.core.local_servers import LocalServersTracker

    manager = SimpleNamespace(tmux_socket_name=lambda: "cloude")
    tracker = LocalServersTracker.for_manager(None, manager)
    assert tracker._socket_name == "cloude"


def test_main_builds_the_tracker_through_for_manager() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "src" / "core" / "boot" / "core.py").read_text()
    assert "LocalServersTracker.for_manager(" in text
    assert "LocalServersTracker(loop=" not in text
