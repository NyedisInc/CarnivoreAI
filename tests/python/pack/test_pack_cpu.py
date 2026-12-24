
from __future__ import annotations

import asyncio
import json
import sqlite3
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import pack_cpu_routes
from src.api.auth import require_auth
from src.core.pack.cpu import PackCpuSampler, PackCpuWatch, signature
from src.core.pack.load import agents, process_summary
from src.core.pack.load.process_tree import Proc
from src.core.resource_push import topics


def test_summarize_process_maps_tools_and_strips_secrets() -> None:
    cases = [
        ("/Users/dev/venv/bin/python3 -m pytest tests/secret_client/test_pay.py --token=tok-test-12345", ("pytest", "test")),
        ("API_KEY=fake_val_abc123 node /Users/dev/repo/node_modules/.bin/vitest run --bail", ("vitest", "test")),
        ("/opt/homebrew/bin/node /Users/dev/repo/node_modules/vite/bin/vite.js build", ("vite", "build")),
        ("claude --dangerously-skip-permissions -p 'super secret prompt with password=hunter2'", ("claude", "agent")),
        ("/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper (Renderer).app/Contents/MacOS/Google Chrome Helper --type=renderer https://secret.example.com/token=xyz", ("chrome helper", "browser")),
        ("/usr/bin/git -C /Users/dev/private/repo status --porcelain", ("git status", "git")),
        ("env FOO=bar /usr/local/bin/blender -b /Users/dev/secret.blend -o //render.png", ("blender", "render")),
        ("python3 -m src.core.mcp_bridge --token=abc", ("mcp-bridge", "mcp")),
        ("python3 /Users/dev/scripts/super_secret_script.py --key=123", ("python", "runtime")),
        ("-zsh", ("zsh", "shell")),
    ]
    for raw, expected in cases:
        label, role = process_summary.summarize_process(raw)
        assert (label, role) == expected, f"got {(label, role)} for {raw}"
        for forbidden in ("/", "\\", "=", "@", "secret", "hunter2", "tok-test", "fake_val_", "dev", "https"):
            assert forbidden not in label.lower(), f"leaked {forbidden!r} in {label!r}"


def test_summarise_includes_procs_and_other_and_respects_max_bytes() -> None:
    procs = [
        Proc(100, 1, 0.0, 2048),
        Proc(101, 100, 15.2, 204800),
        Proc(102, 101, 88.4, 153600),
        Proc(103, 101, 24.0, 51200),
        Proc(200, 1, 0.1, 1024),
        Proc(201, 200, 6.5, 65536),
        Proc(900, 1, 42.3, 409600),
        Proc(901, 1, 1.2, 81920),
    ]
    commands = {
        100: "-zsh",
        101: "claude --resume abc",
        102: "/venv/bin/python3 -m pytest tests/foo.py",
        103: "node /app/node_modules/.bin/vitest run",
        200: "-zsh",
        201: "agy --print",
        900: "/Applications/Blender.app/Contents/MacOS/Blender -b scene.blend",
        901: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    }
    rows = [
        {"session_id": 1, "session_uuid": "u1", "agent_id": 1, "name": "Game", "pids": [100]},
        {"session_id": 2, "session_uuid": "u2", "agent_id": None, "name": "Builder", "pids": [200]},
    ]
    out = agents.summarise(rows, procs, commands=commands, max_procs_per_agent=4, max_other_procs=5)
    game = out["rows"][0]
    assert game["name"] == "Game"
    assert game["proc_count"] == 4
    assert [p["name"] for p in game["procs"]] == ["pytest", "vitest", "claude"]
    assert game["procs"][0]["role"] == "test"
    assert game["procs"][0]["cpu_pct"] == 88.4
    assert out["other"]["cpu_pct"] == 43.5
    assert [p["name"] for p in out["other"]["procs"]] == ["blender", "chrome"]

    many_rows = [{"session_id": i, "session_uuid": f"u-{i:04d}", "agent_id": i, "name": f"Agent-{i}", "pids": [1000 + i]} for i in range(150)]
    many_procs = [Proc(1000 + i, 1, float(150 - i), 10240) for i in range(150)]
    many_cmds = {1000 + i: "claude --resume x" for i in range(150)}
    capped = agents.summarise(many_rows, many_procs, commands=many_cmds, max_bytes=agents.MAX_BYTES)
    assert len(json.dumps(capped, separators=(",", ":"))) < 9 * 1024
    assert len(capped["rows"]) > 10


def test_pack_cpu_sampler_aggregates_pack_and_builds_history(tmp_path) -> None:
    t_wall = [1700000000.0]
    t_mono = [100.0]
    local_cpu = [42.0]

    def fake_local_agents() -> Dict[str, Any]:
        return {
            "rows": [{
                "session_id": 1, "session_uuid": "ses-local", "agent_id": 10, "name": "Game",
                "cpu_pct": 140.0, "rss_mb": 612.0, "proc_count": 3,
                "procs": [
                    {"pid": 501, "name": "pytest", "role": "test", "cpu_pct": 110.0, "rss_mb": 300.0},
                    {"pid": 502, "name": "claude", "role": "agent", "cpu_pct": 30.0, "rss_mb": 312.0},
                ],
            }],
            "truncated": 0, "count": 1,
            "carnivore": {"cpu_pct": 140.0, "rss_mb": 612.0, "agents": 1},
            "machine": {"cpu_pct": 165.0, "rss_mb": 1024.0},
            "other": {
                "cpu_pct": 25.0, "rss_mb": 412.0,
                "procs": [{"pid": 900, "name": "chrome", "role": "browser", "cpu_pct": 25.0, "rss_mb": 412.0}],
            },
        }

    fake_ms = SimpleNamespace(read=lambda _age=0.0: {
        "cpu_percent": local_cpu[0], "cpu_count": 16, "memory_percent": 58.0, "load_1": 3.4,
    })

    peer_view = {
        "machines": [
            {
                "install_id": "iid-self", "label": "desk", "is_self": True, "is_master": True,
                "state": "self", "age_seconds": 0,
                "snapshot": {"load": {"cores": 16, "cpu_percent": 42.0, "memory_percent": 58.0, "load_1": 3.4}},
            },
            {
                "install_id": "iid-studio", "label": "studio", "is_self": False, "is_master": False,
                "state": "connected", "age_seconds": 4,
                "snapshot": {
                    "load": {"cores": 12, "cpu_percent": 68.5, "memory_percent": 71.0, "load_1": 6.2},
                    "pressure": {"pegged": False},
                    "agents": {
                        "rows": [{
                            "session_id": 9, "session_uuid": "ses-studio", "agent_id": None, "name": "Veil Render",
                            "cpu_pct": 320.0, "rss_mb": 2048.0, "proc_count": 2,
                            "procs": [{"pid": 77, "name": "blender", "role": "render", "cpu_pct": 310.0, "rss_mb": 1900.0}],
                        }],
                        "truncated": 0, "count": 1,
                        "carnivore": {"cpu_pct": 320.0, "rss_mb": 2048.0, "agents": 1},
                        "machine": {"cpu_pct": 340.0, "rss_mb": 3000.0},
                        "other": {"cpu_pct": 20.0, "rss_mb": 952.0, "procs": []},
                    },
                },
            },
            {
                "install_id": "iid-offline", "label": "laptop", "is_self": False, "is_master": False,
                "state": "disconnected", "age_seconds": 999, "snapshot": None,
            },
        ]
    }
    fake_wiring = SimpleNamespace(peers=lambda: [], runtime=SimpleNamespace(view=lambda _peers: peer_view))
    sampler = PackCpuSampler(
        lambda: sqlite3.connect(tmp_path / "unused.db"),
        machine_sampler=fake_ms,
        wiring_getter=lambda: fake_wiring,
        local_agents=fake_local_agents,
        clock=lambda: t_wall[0],
        mono=lambda: t_mono[0],
    )

    first = sampler.read(0.0)
    assert first["pack_mode"] is True
    assert [m["label"] for m in first["machines"]] == ["desk", "studio", "laptop"]
    assert first["pack_summary"]["machine_count"] == 3
    assert first["pack_summary"]["reporting_count"] == 2
    assert first["pack_summary"]["total_cores"] == 28
    assert first["pack_summary"]["total_agents"] == 2
    assert first["pack_summary"]["total_carnivore_cpu_pct"] == 460.0
    assert len(first["pack_summary"]["history"]) == 1

    t_wall[0] += 3.0
    t_mono[0] += 3.0
    local_cpu[0] = 55.0
    second = sampler.read(0.0)
    assert len(second["pack_summary"]["history"]) == 2
    assert len(second["machines"][0]["history"]) == 2
    assert signature(first) != signature(second)


def test_pack_cpu_watch_viewer_lease_and_push_notify(tmp_path) -> None:
    async def scenario() -> None:
        now = [0.0]
        notified: List[str] = []
        touched = [0]
        cpu_val = [10.0]

        def fake_read(_max_age: float = 0.0) -> Dict[str, Any]:
            cpu_val[0] += 10.0
            return {
                "machines": [{"install_id": "a", "state": "self", "cpu_percent": cpu_val[0], "carnivore_cpu_pct": 0.0, "agents": []}],
            }

        async def fake_sleep(dt: float) -> None:
            now[0] += dt
            await asyncio.sleep(0)

        fake_sampler = SimpleNamespace(read=fake_read, clear_history=lambda: None)
        watch = PackCpuWatch(
            fake_sampler,  # type: ignore[arg-type]
            touch_pack=lambda: touched.__setitem__(0, touched[0] + 1),
            notify=notified.append,
            sleep=fake_sleep,
            clock=lambda: now[0],
        )
        assert not watch.running
        watch.touch()
        assert watch.running
        assert touched[0] >= 1
        assert watch._task is not None
        await asyncio.wait_for(watch._task, timeout=2.0)
        assert not watch.running
        assert topics.PACK_CPU in notified

    asyncio.run(scenario())


def test_pack_cpu_route_requires_auth_and_returns_payload(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(pack_cpu_routes.router, prefix="/api/v1")

    client_no_auth = TestClient(app)
    res_unauth = client_no_auth.get("/api/v1/pack/cpu")
    assert res_unauth.status_code in (401, 403)

    app.dependency_overrides[require_auth] = lambda: {"sub": "owner"}
    touched = [0]
    fake_payload = {
        "ts": 1700000000,
        "pack_mode": False,
        "pack_summary": {
            "machine_count": 1, "reporting_count": 1, "total_cores": 8,
            "avg_cpu_pct": 12.0, "total_carnivore_cpu_pct": 5.0,
            "total_carnivore_rss_mb": 120.0, "total_agents": 1, "history": [],
        },
        "machines": [{
            "install_id": "local", "label": "desk", "is_self": True, "is_master": True,
            "state": "self", "live": True, "age_seconds": 0, "cores": 8, "cpu_percent": 12.0,
            "busy_cores": 0.96, "load_1": 1.1, "memory_percent": 40.0, "pressure_pegged": False,
            "carnivore_cpu_pct": 5.0, "carnivore_rss_mb": 120.0, "other_cpu_pct": 7.0,
            "other_rss_mb": 300.0, "agent_count": 1, "agents": [], "other_procs": [],
            "truncated_agents": 0, "history": [],
        }],
    }
    fake_watch = SimpleNamespace(
        touch=lambda: touched.__setitem__(0, touched[0] + 1),
        sampler=SimpleNamespace(read=lambda _age=0.0: fake_payload),
    )
    monkeypatch.setattr(pack_cpu_routes, "watch_for", lambda _state: fake_watch)
    client = TestClient(app)
    res = client.get("/api/v1/pack/cpu")
    assert res.status_code == 200
    assert touched[0] == 1
    assert res.json()["machines"][0]["label"] == "desk"
