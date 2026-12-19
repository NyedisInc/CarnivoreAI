
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Literal, Optional

import structlog

logger = structlog.get_logger(__name__)

Tri = Literal["yes", "no", "unknown"]

CLAUDE_INSTALL_COMMAND = "curl -fsSL https://claude.ai/install.sh | bash"
AGY_INSTALL_COMMAND = "curl -fsSL https://antigravity.google/cli/install.sh | bash"


@dataclass(frozen=True)
class Installer:

    provider: str
    label: str
    page: str
    command: Callable[[], str]
    find: Callable[[], Optional[str]]


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _find_claude() -> Optional[str]:
    from src.core.sessions.agent_update import CLAUDE_INSTALL_CANDIDATES

    found = shutil.which("claude")
    if found:
        return found
    places = (Path(candidate).expanduser() for candidate in CLAUDE_INSTALL_CANDIDATES)
    return next((str(place) for place in places if _executable(place)), None)


def _find_codex() -> Optional[str]:
    from src.core.sessions.codex_update import find_installed_codex

    return find_installed_codex()


def _find_agy() -> Optional[str]:
    found = shutil.which("agy")
    if found:
        return found
    native = Path.home() / ".local" / "bin" / "agy"
    return str(native) if _executable(native) else None


def _codex_command() -> str:
    from src.core.launch_profiles.codex_setup import recommended_codex_install_command

    return recommended_codex_install_command()


INSTALLERS: Dict[str, Installer] = {
    "claude": Installer("claude", "claude code", "https://code.claude.com/docs/en/setup", lambda: CLAUDE_INSTALL_COMMAND, _find_claude),
    "codex": Installer("codex", "codex", "https://learn.chatgpt.com/docs/codex/cli", _codex_command, _find_codex),
    "antigravity": Installer(
        "antigravity", "antigravity", "https://antigravity.google/docs/cli/getting-started", lambda: AGY_INSTALL_COMMAND, _find_agy
    ),
}


def installed_state(provider: str) -> Tri:
    try:
        return "yes" if INSTALLERS[provider].find() else "no"
    except (OSError, RuntimeError, ValueError) as exc:
        logger.warning("provider_setup_install_check_failed", provider=provider, error=type(exc).__name__)
        return "unknown"
