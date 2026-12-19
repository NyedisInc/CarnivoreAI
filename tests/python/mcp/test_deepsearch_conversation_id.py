
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from src.core.mcp import deepsearch_tools, tools
from src.core.mcp.caller import AgentCaller
from src.core.mcp.common import ToolError

CALLER = AgentCaller("ses_1", "carnivore_a", "ses_1")


def test_conversation_search_schema_exposes_optional_conversation_id():
    definition = next(d for d in tools.tool_definitions() if d["name"] == "conversation_search")
    schema = definition["inputSchema"]
    assert "conversation_id" in schema["properties"]
    assert schema["properties"]["conversation_id"]["type"] == "string"
    assert "conversation_id" not in schema.get("required", [])


def test_conversation_search_forwards_conversation_id_to_service(monkeypatch):
    seen = {}

    async def fake_search(index, q, *, kinds=None, project=None, conversation_id=None, limit=20, per_group=3):
        seen.update(
            q=q,
            kinds=kinds,
            project=project,
            conversation_id=conversation_id,
            limit=limit,
            per_group=per_group,
        )
        return {"groups": [], "total_conversations": 0, "total_matches": 0}

    monkeypatch.setattr(deepsearch_tools.reader, "default_index", lambda: object())
    monkeypatch.setattr(deepsearch_tools.service, "search", fake_search)

    res = asyncio.run(
        deepsearch_tools.conversation_search(
            SimpleNamespace(),
            CALLER,
            {"q": "handoff", "conversation_id": "  conv-1234-abcd  "},
        )
    )
    assert not res.get("isError")
    assert seen["q"] == "handoff"
    assert seen["conversation_id"] == "conv-1234-abcd"

    seen.clear()
    res2 = asyncio.run(deepsearch_tools.conversation_search(SimpleNamespace(), CALLER, {"q": "handoff"}))
    assert not res2.get("isError")
    assert seen["conversation_id"] is None


@pytest.mark.parametrize("bad", ["", "   ", 123, "x" * 129])
def test_conversation_search_rejects_invalid_conversation_id(bad):
    with pytest.raises(ToolError):
        asyncio.run(deepsearch_tools.conversation_search(SimpleNamespace(), CALLER, {"q": "handoff", "conversation_id": bad}))


def test_conversation_search_filters_by_conversation_id_end_to_end(tmp_path, monkeypatch):
    from tests.python.deepsearch.helpers import build_world, drain, go_ready, mount, rec, scan, teardown
    from tests.python.transcript_source.helpers import CONV, FOLDER

    other = "87654321-dddd-eeee-ffff-ba0987654321"
    built = build_world(tmp_path, monkeypatch)
    try:
        with open(built["main"], "ab") as handle:
            handle.write(rec(5, "unique_rotate_needle in conversation one"))
        (built["corpus"] / FOLDER / f"{other}.jsonl").write_bytes(rec(1, "unique_rotate_needle in conversation two"))
        app = mount(built, monkeypatch)
        scan(built)
        drain(built)
        go_ready(built)
        manager = SimpleNamespace(app=app, gate_waited=True, list_session_infos=lambda: [])

        all_res = asyncio.run(tools.call_tool(manager, CALLER, "conversation_search", {"q": "unique_rotate_needle"}))
        all_body = json.loads(all_res["content"][0]["text"])
        assert set(g["conversation_id"] for g in all_body["groups"]) == {CONV, other}

        one_res = asyncio.run(
            tools.call_tool(manager, CALLER, "conversation_search", {"q": "unique_rotate_needle", "conversation_id": other})
        )
        one_body = json.loads(one_res["content"][0]["text"])
        assert [g["conversation_id"] for g in one_body["groups"]] == [other]
    finally:
        teardown()
