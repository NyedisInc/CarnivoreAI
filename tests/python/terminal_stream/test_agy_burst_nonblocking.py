
from __future__ import annotations

import asyncio
import os
import tempfile
import time
from pathlib import Path

import pytest

from src.core.log_monitor import LogMonitor, _PORT_PATTERN_NAMES
from src.core.tmux_backend import TmuxBackend
from src.utils.patterns import PatternDetector


def test_scan_chunk_prefilter_matches_unfiltered_patterns_and_stays_fast():
    monitor = LogMonitor(None)
    for name in _PORT_PATTERN_NAMES:
        monitor.register_pattern_callback(name, lambda _m: None)

    sample_lines = [
        "plain line with ANSI \x1b[32mgreen\x1b[m and numbers 12345",
        "dev server listening on port 5173",
        "visit http://localhost:3000/dashboard now",
        "proxy at https://app.example.com:18443/api/v1/health",
        "listening at 127.0.0.1:8080 and [::1]:9000",
        "bound to port 4200",
        "development server is ready",
    ]
    filler = "│   190  import { renderCell } from './cell'; // export viewport support\x1b[K"
    burst = "\n".join(sample_lines + [filler] * 18_000)

    t0 = time.monotonic()
    matches = monitor.scan_chunk(burst)
    elapsed_ms = (time.monotonic() - t0) * 1000.0

    expected = []
    detector = PatternDetector()
    for i, line in enumerate(burst.split("\n")):
        if not line.strip():
            continue
        for pname, rx in detector.PATTERNS.items():
            if pname not in _PORT_PATTERN_NAMES:
                continue
            m = rx.search(line)
            if m:
                expected.append((pname, i, m.group(0)))

    actual = [(m.pattern_name, m.line_number, m.matched_text) for m in matches]
    assert actual == expected
    assert len(actual) >= 7
    assert elapsed_ms < 500.0, f"scan_chunk took {elapsed_ms:.1f} ms on 1.2 MB burst"


@pytest.mark.asyncio
async def test_drain_to_eof_yields_cooperatively_during_large_burst():
    chunks_seen = 0
    peer_ran_mid_drain = False
    drain_finished = False

    def on_output(chunk: bytes) -> None:
        nonlocal chunks_seen
        chunks_seen += 1

    backend = TmuxBackend(
        session_id="ses_burst_test",
        working_dir=Path("/tmp"),
        on_output=on_output,
        session_name="cloude_burst_test",
    )

    payload = b"A" * (65536 * 10)
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tf.write(payload)
        temp_path = tf.name

    try:
        fd = os.open(temp_path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            async def peer_task() -> None:
                nonlocal peer_ran_mid_drain
                await asyncio.sleep(0)
                if not drain_finished:
                    peer_ran_mid_drain = True

            peer = asyncio.create_task(peer_task())
            drained = await backend._drain_to_eof(fd)
            drain_finished = True
            await peer

            assert drained == len(payload)
            assert chunks_seen == 10
            assert peer_ran_mid_drain is True, "_drain_to_eof starved the event loop across a 640 KiB burst"
        finally:
            os.close(fd)
    finally:
        os.unlink(temp_path)
