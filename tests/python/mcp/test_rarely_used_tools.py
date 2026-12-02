
from __future__ import annotations

from src.core.mcp import tool_switches, tools
from src.core.mcp.deprecated_tools import DEPRECATED
from src.core.mcp.restored_tools import RESTORED_OFF


def test_rarely_used_tools_are_registered_and_default_off() -> None:
    assert "session_external_stop" in tool_switches.RARELY_USED
    assert tool_switches.RARELY_USED <= set(tools.tool_names())
    assert not (tool_switches.RARELY_USED & (DEPRECATED | RESTORED_OFF)), "a name is in one off-by-default set, never two"
    assert tool_switches.SHIPPED_DEFAULT_OFF == DEPRECATED | RESTORED_OFF | tool_switches.RARELY_USED
