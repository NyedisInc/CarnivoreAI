
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from types import SimpleNamespace

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_mcp_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_mcp_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

from src.api import auto_sleep_routes  # noqa: E402
from src.core.mcp import pending, session_target, tools  # noqa: E402
from src.core.mcp.caller import AgentCaller  # noqa: E402
from tests.python.beast_mode.grid import arm as arm_beast  # noqa: E402

PANE = AgentCaller("ses_cloude_a", "cloude_a", "ses_cloude_a")
EXTERNAL = AgentCaller("mcp-token:1", "mcp-token:1", "mcp-token:1", token_name="chatgpt-tunnel")
MINE = "dddddddd-4444-4444-8444-444444444444"
OTHER = "eeeeeeee-5555-4555-8555-555555555555"


class View:

    gate_waited = False

    def __init__(self):
        self.app = SimpleNamespace(state=SimpleNamespace())

    async def list_session_infos(self):
        return [SimpleNamespace(claude_title=None, tmux_session="cloude_b", host_key="local", session_row_id=9, label=None,
                                host_label="here", session=SimpleNamespace(id="ses_cloude_b", working_dir="/w", tmux_created_epoch=1))]

    async def list_peer_infos(self):
        return []

    def fresh(self):
        return self


@pytest.fixture()
def world(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"keep": 1, "auto_sleep": {"keep_awake": [OTHER]}}))
    published: list = []
    monkeypatch.setattr(auto_sleep_routes, "_config_path", lambda: config)
    monkeypatch.setattr(auto_sleep_routes, "_names_for", lambda uuids: [{MINE: "cloude_b", OTHER: "cloude_o"}[u] for u in uuids])
    monkeypatch.setattr(auto_sleep_routes, "_changed", lambda request: published.append("auto_sleep"))
    monkeypatch.setattr(session_target, "_session_uuid_of_row", lambda row_id: MINE)
    monkeypatch.setattr(pending, "_store", pending.PendingActions())
    monkeypatch.setattr(pending, "MAX_WAIT_SECONDS", 0.05)
    arm_beast(monkeypatch, lambda: False)
    return SimpleNamespace(stored=lambda: json.loads(config.read_text())["auto_sleep"]["keep_awake"], published=published)


def _call(enabled, caller=PANE) -> dict:
    answer = asyncio.run(tools.call_tool(View(), caller, "session_keep_awake_set", {"target": "cloude_b", "enabled": enabled}))
    return {"isError": answer.get("isError"), **json.loads(answer["content"][0]["text"])}


def test_on_off_and_retry_leave_the_other_session_alone(world):
    on = _call(True)
    assert not on["isError"] and on["keep_awake"] is True and on["session_uuid"] == MINE
    assert sorted(on["keep_awake_sessions"]) == ["cloude_b", "cloude_o"]
    assert world.stored() == [OTHER, MINE] and world.published == ["auto_sleep"]
    assert _call(True)["keep_awake"] is True and world.stored() == [OTHER, MINE]
    off = _call(False)
    assert off["keep_awake"] is False and off["keep_awake_sessions"] == ["cloude_o"] and world.stored() == [OTHER]


def test_an_external_token_waits_for_the_owner(world):
    held = _call(True, EXTERNAL)
    assert held["status"] == "pending" and world.stored() == [OTHER] and world.published == []


def test_enabled_must_be_a_boolean(world):
    answer = asyncio.run(tools.call_tool(View(), PANE, "session_keep_awake_set", {"target": "cloude_b", "enabled": "yes"}))
    assert answer["isError"] is True and world.stored() == [OTHER]
