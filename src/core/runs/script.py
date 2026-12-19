
from __future__ import annotations

import os
import shlex
import shutil
from pathlib import Path
from typing import Optional

from src.core.pack.jobs.recipe import login_shell

RUNS_DIR = "runs"
MAX_COMMAND_CHARS = 16_000


class RunScriptError(Exception):
    pass


def channel(run_id: str) -> str:
    return f"carnivore-run-{run_id}"


def run_dir(state_dir: Path, run_id: str) -> Path:
    return Path(state_dir) / RUNS_DIR / run_id


def _put(path: Path, text: str, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def wrapper_text(folder: Path, run_id: str, tmux_path: str, socket_name: str, shell: str) -> str:
    q = shlex.quote
    code_tmp, code = q(str(folder / "exit_code.tmp")), q(str(folder / "exit_code"))
    return (
        "#!/bin/sh\n"
        f"# Carnivore run terminal {run_id} (issue #3359). Written by src/core/runs/script.py; removed when the run is reaped.\n"
        "__carnivore_run_done() {\n"
        "  code=$?\n"
        f"  printf '%s\\n' \"$code\" > {code_tmp} && mv -f {code_tmp} {code}\n"
        "  if [ -n \"$TMUX\" ]; then\n"
        f"    {q(tmux_path)} -S \"${{TMUX%%,*}}\" wait-for -S {q(channel(run_id))} >/dev/null 2>&1\n"
        "  else\n"
        f"    {q(tmux_path)} -L {q(socket_name)} wait-for -S {q(channel(run_id))} >/dev/null 2>&1\n"
        "  fi\n"
        "}\n"
        "trap __carnivore_run_done EXIT\n"
        "trap 'exit 129' HUP\n"
        "trap 'exit 143' TERM\n"
        f"{q(shell)} -l {q(str(folder / 'command'))}\n"
    )


def write_run_files(state_dir: Path, run_id: str, command: str, *, tmux_path: str, socket_name: str,
                    shell: Optional[str] = None) -> Path:
    if not command.strip():
        raise RunScriptError("the command is empty")
    if len(command) > MAX_COMMAND_CHARS:
        raise RunScriptError(f"the command is longer than {MAX_COMMAND_CHARS} characters")
    folder = run_dir(state_dir, run_id)
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        folder.parent.chmod(0o700)
        _put(folder / "command", command if command.endswith("\n") else command + "\n", 0o600)
        wrapper = folder / "run.sh"
        _put(wrapper, wrapper_text(folder, run_id, tmux_path, socket_name, shell or login_shell()), 0o700)
    except OSError as exc:
        raise RunScriptError(f"write the run's files: {type(exc).__name__}") from exc
    return wrapper


def read_exit_code(state_dir: Path, run_id: str) -> Optional[int]:
    try:
        text = (run_dir(state_dir, run_id) / "exit_code").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def remove_run_files(state_dir: Path, run_id: str) -> None:
    folder = run_dir(state_dir, run_id)
    if not folder.exists():
        return
    try:
        shutil.rmtree(folder)
    except OSError as exc:
        raise RunScriptError(f"remove the run's files: {type(exc).__name__}") from exc
