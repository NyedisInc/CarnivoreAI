
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.agy import transcripts

FAMILY = transcripts.FAMILY


def agy_home() -> Path:
    return Path(transcripts.AGY_HOME)


def valid_id(conversation_id: Optional[str]) -> bool:
    return transcripts.valid_id(conversation_id)


def conversation_ids(home: Path) -> List[str]:
    return transcripts.stored_ids(home)


def conversation_files(conversation_id: str, home: Path) -> List[Dict[str, Any]]:
    return transcripts.carry_files(conversation_id, home)


def state_folder(state_dir: Path) -> Path:
    from src.core.agy import state  # noqa: PLC0415

    return state.state_folder(state_dir)


def profile_is_agy(profile_id: Optional[str]) -> bool:
    from src.config import settings  # noqa: PLC0415
    from src.core.agy import identity

    return identity.is_agy_agent_type(profile_id, settings.get_launch_profiles())


__all__ = ["FAMILY", "agy_home", "conversation_files", "conversation_ids", "profile_is_agy", "state_folder", "valid_id"]
