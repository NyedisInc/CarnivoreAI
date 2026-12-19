
from __future__ import annotations

import asyncio
import os
import shutil
from typing import Any, Dict, Optional

import structlog

from src.config.agent_command import claude_cli_path
from src.config.launch_profiles import LaunchProfile
from src.core.sessions.codex_update import find_installed_codex

logger = structlog.get_logger()

CHECK_TIMEOUT_SECONDS = 5.0

_ENV_KEEP = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR")

_OUTPUT_CHARS = 300


def harness_binary(harness: str) -> Optional[str]:
    if harness == "claude":
        found = claude_cli_path(None)
        return found if shutil.which(found) or os.path.isabs(found) else None
    if harness == "codex":
        return find_installed_codex()
    if harness == "shell":
        from src.core.launch_profiles.launch_shell import interactive_shell_path

        return interactive_shell_path()
    return None


def scrubbed_env(binary: Optional[str] = None) -> Dict[str, str]:
    env = {name: os.environ[name] for name in _ENV_KEEP if name in os.environ}
    if binary and os.path.isabs(binary):
        folder = os.path.dirname(binary)
        parts = env.get("PATH", "").split(os.pathsep) if env.get("PATH") else []
        if folder and folder not in parts:
            env["PATH"] = os.pathsep.join([*parts, folder])
    env["TERM"] = "dumb"
    return env


async def run_check(profile: LaunchProfile) -> Dict[str, Any]:
    if profile.harness not in ("claude", "codex", "shell"):
        return {"status": "not_checkable", "binary": None, "output": f"{profile.harness} has no known binary", "exit_code": None}
    binary = harness_binary(profile.harness)
    if binary is None:
        return {"status": "missing", "binary": None, "output": f"{profile.harness} is not installed", "exit_code": None}
    try:
        proc = await asyncio.create_subprocess_exec(
            binary, *(("-c", "exit 0") if profile.harness == "shell" else ("--version",)), env=scrubbed_env(binary), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    except OSError as exc:
        return {"status": "missing", "binary": binary, "output": f"could not start: {exc.strerror or exc}", "exit_code": None}
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), CHECK_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return {"status": "timeout", "binary": binary, "output": f"no answer in {int(CHECK_TIMEOUT_SECONDS)} seconds", "exit_code": None}
    text = out.decode("utf-8", "replace").strip()[:_OUTPUT_CHARS]
    status = "ok" if proc.returncode == 0 else "failed"
    logger.info("launch_profile_check", profile_id=profile.id, harness=profile.harness, status=status)
    return {"status": status, "binary": binary, "output": text, "exit_code": proc.returncode}
