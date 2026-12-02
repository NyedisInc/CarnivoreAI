
from __future__ import annotations

import functools
import os
import shlex
import shutil
from dataclasses import dataclass
from typing import Optional, Tuple

import structlog

try:
    import pwd
except ImportError:
    pwd = None  # type: ignore[assignment]

logger = structlog.get_logger()

POSIX_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ksh93", "mksh", "ash"})

_RC_FILES = {
    "zsh": ("~/.zshrc",),
    "bash": ("~/.bashrc", "~/.bash_profile"),
    "ksh": ("~/.kshrc",),
    "ksh93": ("~/.kshrc",),
}
_ENV_RC = ('"$ENV"',)
_FALLBACK_SHELL = "/bin/sh"


@dataclass(frozen=True)
class LaunchShell:

    path: str
    word: str
    rc: Tuple[str, ...]
    interactive: bool = False


def _runnable(candidate: Optional[str]) -> Optional[str]:
    text = (candidate or "").strip()
    if not text:
        return None
    found = text if os.sep in text else shutil.which(text)
    if found and os.path.isfile(found) and os.access(found, os.X_OK):
        return found
    return None


def _workspace_default_shell() -> str:
    try:
        from src.config import settings

        return (settings.load_auth_config().workspace.default_shell or "").strip()
    except (OSError, ValueError, AttributeError, ImportError) as exc:
        logger.warning("launch_shell_workspace_unreadable", error=str(exc))
        return ""


def _login_shell() -> Optional[str]:
    found = _runnable(os.environ.get("SHELL"))
    if found or pwd is None:
        return found
    try:
        return _runnable(pwd.getpwuid(os.getuid()).pw_shell)
    except KeyError:
        return None


def _command_word(path: str) -> str:
    name = os.path.basename(path)
    return name if shutil.which(name) == path else path


@functools.lru_cache(maxsize=16)
def _resolve(wanted: Optional[str]) -> LaunchShell:
    chosen = wanted or _FALLBACK_SHELL
    name = os.path.basename(chosen).lstrip("-")
    if name not in POSIX_SHELLS:
        logger.warning("launch_shell_not_posix", login_shell=chosen, using=_FALLBACK_SHELL)
        chosen, name = _posix_stand_in()
    if name == "bash":
        return LaunchShell(chosen, _command_word(chosen), (), interactive=True)
    return LaunchShell(chosen, _command_word(chosen), _RC_FILES.get(name, _ENV_RC))


def _posix_stand_in() -> Tuple[str, str]:
    for name, rc in (("zsh", "~/.zshrc"), ("bash", "~/.bashrc")):
        found = _runnable(name)
        if found and os.path.isfile(os.path.expanduser(rc)):
            return found, name
    return _runnable(_FALLBACK_SHELL) or _FALLBACK_SHELL, "sh"


def interactive_shell_path() -> str:
    return _login_shell() or launch_shell().path


def launch_shell(default_shell: Optional[str] = None) -> LaunchShell:
    wanted = _runnable(default_shell if default_shell is not None else _workspace_default_shell())
    return _resolve(wanted or _login_shell())


def rc_source(shell: Optional[LaunchShell] = None) -> str:
    rcs = (shell or launch_shell()).rc
    if not rcs:
        return ":"
    chain = "; el".join(f"if [ -r {rc} ]; then . {rc}" for rc in rcs)
    return f"{chain}; fi >/dev/null 2>&1 </dev/null"


def source_file(path: str) -> str:
    return f". {shlex.quote(path)}"


def wrap(inner: str, *, source_rc: bool, shell: Optional[LaunchShell] = None) -> str:
    sh = shell or launch_shell()
    body = f"{rc_source(sh)}; {inner}" if source_rc and sh.rc else inner
    flag = "-ic" if source_rc and sh.interactive else "-c"
    return f"{shlex.quote(sh.word)} {flag} {shlex.quote(body)}"
