
from __future__ import annotations

import os
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, FrozenSet, Mapping, Optional, Tuple

import structlog

logger = structlog.get_logger()

_FOLDER = re.compile(r"_(HOME|ROOT|DIR)$")
FRESH_S = 600.0
TIMEOUT_S = 20.0


def pick(values: Mapping[str, str], asked: FrozenSet[str]) -> Dict[str, str]:
    starts = tuple(name for name in asked if name.endswith("_"))
    return {name: value for name, value in values.items()
            if name == "PATH" or name in asked or _FOLDER.search(name) or (starts and name.startswith(starts))}


class ShellValues:

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: Dict[str, str] = {}
        self._asked: FrozenSet[str] = frozenset()
        self._made: Tuple[int, ...] = ()
        self._until = 0.0

    def _covers(self, asked: FrozenSet[str]) -> bool:
        return bool(self._values) and asked <= self._asked and self._made == _startup_files()

    def read(self, asked: FrozenSet[str]) -> Mapping[str, str]:
        with self._lock:
            if not self._covers(asked):
                self._ask(asked)
            values = self._values
        if time.monotonic() > self._until:
            self._renew(asked)
        return values

    def known(self, asked: FrozenSet[str]) -> Optional[Mapping[str, str]]:
        if time.monotonic() > self._until or not self._covers(asked):
            self._renew(asked)
        return self._values if self._values and asked <= self._asked else None

    def _renew(self, asked: FrozenSet[str]) -> None:
        def ask() -> None:
            with self._lock:
                self._ask(asked)

        if not self._lock.locked():
            threading.Thread(target=ask, name="shell-values", daemon=True).start()

    def _ask(self, asked: FrozenSet[str]) -> None:
        made = _startup_files()
        if answer := _ask_shell():
            self._asked, self._made = asked | self._asked, made
            self._values = pick(answer, self._asked)
            self._until = time.monotonic() + FRESH_S


def _startup_files() -> Tuple[int, ...]:
    from src.core.launch_profiles.launch_shell import launch_shell

    stamps = []
    for name in (*launch_shell().rc, "~/.zshenv", "~/.bashrc"):
        try:
            stamps.append(Path(name).expanduser().stat().st_mtime_ns)
        except OSError:
            stamps.append(0)
    return tuple(stamps)


def _ask_shell() -> Dict[str, str]:
    from src.core.shared_helpers.start import basic_env
    from src.core.shell_init import rc_prefixed

    try:
        done = subprocess.run(shlex.split(rc_prefixed("/usr/bin/env -0")), env=basic_env(), cwd=os.path.expanduser("~"),
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIMEOUT_S,
                              start_new_session=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("shared_helpers_shell_failed", error=type(exc).__name__)
        return {}
    pairs = (item.partition("=") for item in done.stdout.decode("utf-8", "replace").split("\0"))
    return {name: value for name, sep, value in pairs if sep}


SHELL = ShellValues()
