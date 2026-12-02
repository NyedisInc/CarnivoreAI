
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.core.mcp import catalog_tools
from src.core.mcp.common import ToolError

ITEMS = [{"id": "a/skill", "kind": "skill", "installed": None}, {"id": "a/cc", "kind": "plugin", "installed": None},
         {"id": "a/side", "kind": "cplug", "installed": {"x": 1}}]


class _Body:

    def model_dump(self, mode: str = "json") -> dict:
        return {"items": [dict(i) for i in ITEMS], "untrusted": []}


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch):
    from src.api import catalog_routes

    async def fake_route(_request):
        return _Body()

    monkeypatch.setattr(catalog_routes, "list_catalog_items", fake_route)
    monkeypatch.setattr(catalog_tools, "_request", lambda manager: None)

    def run(args: dict) -> list:
        out = asyncio.run(catalog_tools.catalog_items_list(SimpleNamespace(), None, args))
        return [i["id"] for i in _items_of(out)]

    return run


def _items_of(out) -> list:
    if isinstance(out, dict) and "items" in out:
        return out["items"]
    import json
    for part in out.get("content", []) if isinstance(out, dict) else []:
        if part.get("type") == "text":
            return json.loads(part["text"])["items"]
    raise AssertionError(f"no items in {out!r}")


def test_kind_plugin_matches_cplug_and_plugin(listed) -> None:
    assert sorted(listed({"kind": "plugin"})) == ["a/cc", "a/side"]


def test_kind_cplug_matches_both_too(listed) -> None:
    assert sorted(listed({"kind": "cplug"})) == ["a/cc", "a/side"]


def test_other_kind_and_no_kind_unchanged(listed) -> None:
    assert listed({"kind": "skill"}) == ["a/skill"]
    assert len(listed({})) == 3
    assert listed({"installed_only": True}) == ["a/side"]
