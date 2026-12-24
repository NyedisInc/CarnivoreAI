
from __future__ import annotations

import copy
from typing import Any, Dict, Iterator, Optional

PHRASE_KEY = "acknowledge_unattended"
UNATTENDED = "unattended"


def _nodes(value: Any) -> Iterator[Dict[str, Any]]:
    todo = [value]
    while todo:
        node = todo.pop()
        if isinstance(node, dict):
            yield node
            todo.extend(node.values())
        elif isinstance(node, (list, tuple)):
            todo.extend(node)


def agents(target: Any) -> Iterator[Dict[str, Any]]:
    return (node for node in _nodes(target) if node.get("kind") == "agent" or "permission" in node)


def is_unattended(target: Any) -> bool:
    return any(agent.get("permission") == UNATTENDED for agent in agents(target))


def carries_phrase(target: Any) -> bool:
    return any(PHRASE_KEY in node for node in _nodes(target))


def stamped(target: Any, phrase: Optional[str]) -> Any:
    out = copy.deepcopy(target)
    for node in _nodes(out):
        node.pop(PHRASE_KEY, None)
        if phrase is not None and node.get("permission") == UNATTENDED:
            node[PHRASE_KEY] = phrase
    return out
