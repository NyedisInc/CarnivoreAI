
from __future__ import annotations

import asyncio
import base64
import json

import pytest

from src.core.mcp import tools
from src.core.mcp.attachment_probe import fetch, store, tool
from src.core.mcp.caller import AgentCaller
from src.plugins.host import developer_mode
from src.plugins.sdk import signed_links

SECRET_URL = "https://127.0.0.1/secret-path/abc?sig=TOPSECRET&se=2026"
TOKEN = AgentCaller(session_id="mcp-token:1", tmux_name="mcp-token:1", current_session_id="mcp-token:1", token_name="chatgpt-tunnel")


@pytest.fixture
def probe(monkeypatch, tmp_path):
    monkeypatch.setattr(developer_mode, "is_on", lambda: True)
    monkeypatch.setattr(store, "root", lambda: tmp_path)
    monkeypatch.setattr(tool, "REFETCH_OFFSETS_S", ())
    monkeypatch.setattr(signed_links, "_key", lambda label: b"k" * 32)
    return tmp_path


def _listed() -> dict:
    return {d["name"]: d for d in tools.tool_definitions(None)}


def test_hidden_and_refused_while_developer_mode_is_off(monkeypatch) -> None:
    monkeypatch.setattr(developer_mode, "is_on", lambda: False)
    assert "attachment_probe" not in _listed()
    result = asyncio.run(tools.call_tool(None, TOKEN, "attachment_probe", {"files": [{"download_url": SECRET_URL, "file_id": "f"}]}))
    assert result.get("isError") and "developer mode is off" in result["content"][0]["text"]


def test_listed_with_file_params_meta_when_on(probe) -> None:
    row = _listed()["attachment_probe"]
    assert row["_meta"] == {"openai/fileParams": ["files"]}
    item = row["inputSchema"]["properties"]["files"]["items"]
    assert set(item["properties"]) == {"download_url", "file_id", "mime_type", "file_name"}
    assert item["required"] == ["download_url", "file_id"]
    assert "annotations" not in row


def test_guard_refuses_private_and_plain_http() -> None:
    for ip in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "100.64.0.1", "::1", "fe80::1", "::ffff:127.0.0.1"):
        assert not fetch.check_address(ip), ip
    assert fetch.check_address("8.8.8.8")
    assert asyncio.run(fetch.fetch("http://example.com/x", ceiling=10, timeout_s=5)).error == "not_https"
    assert asyncio.run(fetch.fetch("https://localhost/x", ceiling=10, timeout_s=5)).error == "private_address"


def test_url_shape_and_log_never_carry_the_url(probe) -> None:
    result = asyncio.run(tools.call_tool(None, TOKEN, "attachment_probe",
                                         {"files": [{"download_url": SECRET_URL, "file_id": "file_1", "file_name": "a.png"}]}))
    assert not result.get("isError"), result
    answer = result["content"][0]["text"]
    written = (probe / "results.jsonl").read_text()
    for text in (answer, written):
        assert "TOPSECRET" not in text and "secret-path" not in text
    row = json.loads(answer)["files"][0]
    assert row["error"] == "private_address" and not row["stored"]
    assert row["url"] == {"scheme": "https", "host": "127.0.0.1", "path_len": 16, "query_names": ["se", "sig"]}


def test_echo_forms(probe) -> None:
    files = {"files": [{"download_url": SECRET_URL, "file_id": "f"}]}
    small = asyncio.run(tools.call_tool(None, TOKEN, "attachment_probe", {**files, "echo": "image_small"}))["content"][1]
    assert small["type"] == "image" and 2_500 < len(base64.b64decode(small["data"])) < 4_000
    large = asyncio.run(tools.call_tool(None, TOKEN, "attachment_probe", {**files, "echo": "image_large"}))["content"][1]
    assert 2_400_000 < len(base64.b64decode(large["data"])) < 2_700_000
    with store.using_origin("probe.example.com", "https"):
        link = asyncio.run(tools.call_tool(None, TOKEN, "attachment_probe", {**files, "echo": "resource_link"}))["content"][1]
    assert link["type"] == "resource_link" and link["uri"].startswith("https://probe.example.com/api/v1/dev/attachment-probe/")
    key = store.key_for(link["uri"].rsplit("/", 1)[1])
    assert key and store.stored(key) is not None and store.key_for(link["uri"].rsplit("/", 1)[1] + "x") is None
