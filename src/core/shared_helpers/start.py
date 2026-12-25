
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from src.core.shared_helpers import shell_values
from src.core.shared_helpers.named import Helper, filled_env, references

ENV_NAMES = ("HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "HTTP_PROXY", "HTTPS_PROXY",
             "NO_PROXY", "http_proxy", "https_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS")

_PACKAGE = re.compile(r"((?:@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*)(?:@(\d+\.\d+\.\d+(?:[-+][\w.+-]+)?))?")


class HelperError(RuntimeError):
    pass


@dataclass(frozen=True)
class Start:

    argv: Tuple[str, ...]
    env: Mapping[str, str]
    cwd: str
    made_from: Tuple[Any, ...]

    def digest(self) -> str:
        command, _env, *files = self.made_from
        return hashlib.sha256(json.dumps([command, *files]).encode("utf-8")).hexdigest()


def search_path() -> str:
    from src.core.launch_profiles.installed import path_with_install_dirs

    return path_with_install_dirs(os.environ.get("PATH", os.defpath))


def basic_env() -> Dict[str, str]:
    return {**{name: os.environ[name] for name in ENV_NAMES if name in os.environ}, "PATH": search_path()}


def find_program(command: str, path: Optional[str] = None) -> Optional[str]:
    found = shutil.which(command, path=path or search_path())
    return found if found and os.path.isabs(found) else None


def _read_package(folder: Path) -> Dict[str, Any]:
    try:
        doc = json.loads((folder / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def installed_package(npx: str, args: Sequence[str]) -> Optional[Tuple[List[str], str]]:
    rest = list(args)
    while rest and rest[0] in ("-y", "--yes"):
        rest.pop(0)
    wanted = _PACKAGE.fullmatch(rest[0]) if rest else None
    node = Path(npx).with_name("node")
    if wanted is None or not os.access(node, os.X_OK):
        return None
    line = hashlib.sha512(rest[0].encode("utf-8")).hexdigest()[:16]
    folder = Path("~/.npm/_npx").expanduser() / line / "node_modules" / wanted[1]
    package = _read_package(folder)
    version, programs = package.get("version"), package.get("bin")
    if isinstance(programs, dict):
        files = set(map(str, programs.values()))
        programs = files.pop() if len(files) == 1 else programs.get(wanted[1].rpartition("/")[2])
    if not isinstance(version, str) or (wanted[2] and version != wanted[2]) or not isinstance(programs, str):
        return None
    file = (folder / programs).resolve()
    try:
        with file.open("rb") as handle:
            if not file.is_relative_to(folder.resolve()) or b"node" not in handle.readline(200):
                return None
    except OSError:
        return None
    return [str(node), str(file), *rest[1:]], version


def _command(entry: Mapping[str, Any], path: Optional[str]) -> Optional[Tuple[List[str], str]]:
    program = (find_program(entry["command"], path) if path else None) or find_program(entry["command"])
    if program is None:
        return None
    args = list(entry.get("args") or [])
    straight = installed_package(program, args) if os.path.basename(entry["command"]) == "npx" else None
    return straight or ([program, *args], "")


def _asks(helper: Helper) -> FrozenSet[str]:
    return references(helper.entry) | {re.sub(r"\W", "_", helper.name).upper() + "_"}


def can_start(helper: Helper) -> bool:
    values: Mapping[str, str] = {}
    if helper.wants_shell:
        known = shell_values.SHELL.known(_asks(helper))
        if known is None or filled_env(helper.entry, known) is None:
            return False
        values = known
    return _command(helper.entry, values.get("PATH")) is not None


def prepare(helper: Helper, folder: Optional[str] = None) -> Start:
    entry = helper.entry
    values = shell_values.SHELL.read(_asks(helper)) if helper.wants_shell else {}
    own, line = filled_env(entry, values), _command(entry, values.get("PATH"))
    if line is None:
        raise HelperError(f"the {helper.name} helper's program was not found")
    if own is None:
        raise HelperError(f"the {helper.name} helper needs a value that your shell's startup files do not set")
    argv, version = line
    stamps = []
    for word in argv:
        try:
            stamps.append(os.stat(word).st_mtime_ns if os.path.isabs(word) else 0)
        except OSError:
            stamps.append(0)
    env = {**basic_env(), **shell_values.pick(values, _asks(helper)), **own}
    cwd = folder if folder and os.path.isdir(folder) else os.path.expanduser("~")
    return Start(tuple(argv), env, cwd, (argv, tuple(sorted(own.items())), sorted(own), version, *stamps))


def warm(marked: Sequence[str]) -> None:
    from src.core.account_switch.shared_mcp import read_servers, shared_mcp_path
    from src.core.shared_helpers.named import owners_helpers, plugin_helpers

    helpers = [*owners_helpers(read_servers(shared_mcp_path()) or {}, marked).values(),
               *(helper for helper, _key, _root in plugin_helpers(marked))]
    asked = [_asks(helper) for helper in helpers if helper.wants_shell]
    if asked:
        shell_values.SHELL.known(frozenset().union(*asked))
