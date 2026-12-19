
from __future__ import annotations

from typing import Any, Optional

from src.core.agent_families import DEFAULT_FAMILY
from src.core.attention.evidence import observed_conversation_uuid

ROTATE_OFFER_BYTES: int = 500 * 1000 * 1000


def rotate_offered(*, family: Optional[str], live: bool, remote: bool, size: Optional[int]) -> bool:
    if size is None or not live or remote:
        return False
    return (family or DEFAULT_FAMILY) == DEFAULT_FAMILY and size > ROTATE_OFFER_BYTES


def observation_size(observation: Any) -> Optional[int]:
    size = getattr(getattr(observation, "evidence", None), "conversation_bytes", None)
    return size if isinstance(size, int) else None


def observation_offer(observation: Any) -> Optional[str]:
    if observation is None or getattr(observation, "stale", False):
        return None
    evidence = getattr(observation, "evidence", None)
    family = getattr(evidence, "agent_family", None)
    if not rotate_offered(family=family, live=True, remote=False, size=observation_size(observation)):
        return None
    return observed_conversation_uuid(evidence) or None
