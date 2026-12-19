
from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any, Dict, Optional

from src.core.agy.identity import is_agy_profile

LINE_ENV = "CARNIVORE_AGY_LAUNCH_LINE"
OSC_ENV = "AGY_CLI_OSC7501"


def launch_env(launch_line: Optional[str]) -> Dict[str, str]:
    env = {OSC_ENV: "on"}
    if launch_line:
        env[LINE_ENV] = launch_line
    return env


def _ensure_bridge() -> None:
    from src.config import settings  # noqa: PLC0415
    from src.core.agy.install import ensure_installed  # noqa: PLC0415

    ensure_installed(Path(settings.get_state_dir()))


_RESUME = re.compile(r"(?:--conversation|--resume|-r)[ =]+['\"]?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.IGNORECASE)


GUARD_MARK = ": carnivore-agy-resume-guard; "


def resume_guard(command: str) -> str:
    found = _RESUME.search(command or "")
    if found is None:
        return ""
    cid = found.group(1).lower()
    store = '"${HOME}/.gemini/antigravity-cli"'
    say = shlex.quote(f"carnivore: antigravity conversation {cid} is not on this computer (it may be offloaded to the backup vault, or half restored). agy was not started: it would have begun a new conversation without the old context. restore the conversation, then start the session again.")
    return f"{GUARD_MARK}[ -f {store}/conversations/{cid}.db ] || {{ echo {say} >&2; exit 1; }}; "


def wrap_command(profile: Any, command: str, launch_line: Optional[str]) -> str:
    if not is_agy_profile(profile):
        return command
    _ensure_bridge()
    assigns = " ".join("%s=%s" % (k, shlex.quote(v)) for k, v in launch_env(launch_line).items())
    return "export %s; %s%s" % (assigns, "" if GUARD_MARK in command else resume_guard(command), command)
