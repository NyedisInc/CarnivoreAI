
from __future__ import annotations

import os
import shlex

from src.core.launch_profiles import launch_shell



def _install_dirs_on_path() -> str:
    from src.core.kill_guard.shims import pane_guard_dir
    from src.core.launch_profiles.installed import path_with_install_dirs

    guard = pane_guard_dir()
    folders = [d for d in path_with_install_dirs("").split(os.pathsep) if d]
    if not folders and not guard:
        return ""
    text = ""
    if guard:
        text += f'PATH={shlex.quote(guard)}":$PATH"; '
    for folder in folders:
        quoted = shlex.quote(folder)
        text += f'case ":$PATH:" in *":"{quoted}":"*) ;; *) PATH="$PATH":{quoted};; esac; '
    return text + "export PATH; "


def rc_prefixed(command: str) -> str:
    return launch_shell.wrap(f"{_install_dirs_on_path()}{command}", source_rc=True)
