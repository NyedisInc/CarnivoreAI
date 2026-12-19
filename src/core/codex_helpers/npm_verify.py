
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, List, Optional

import structlog

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import install_kind, npm_version
from src.core.codex_helpers.handshake import HandshakeResult, probe_host
from src.core.codex_helpers.install_kind import Install
from src.core.codex_helpers.quarantine import QuarantineUnreadable, read_attribute

if TYPE_CHECKING:
    from src.core.codex_helpers.update import BrewRun

logger = structlog.get_logger(__name__)

Runner = Callable[[List[str], float, Dict[str, str]], "BrewRun"]


def _is_macho(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(4) in K.MACHO_MAGICS
    except OSError:
        return False


def starters_of(info: Install) -> List[Path]:
    if info.native_dir is None:
        return []
    return [info.native_dir / name for name in K.HELPER_NAMES if (info.native_dir / name).is_file()]


def programs_of(info: Install) -> List[Path]:
    if info.native_dir is None:
        return []
    found = starters_of(info)
    for root, _dirs, files in os.walk(info.native_dir.parent):
        for name in sorted(files):
            path = Path(root) / name
            if path not in found and not path.is_symlink() and _is_macho(path):
                found.append(path)
    return found


def _tail(text: str) -> str:
    return (text or "").strip()[-K.BREW_DETAIL_CHARS:]


def _signature(path: Path, runner: Runner, env: Dict[str, str]) -> Optional[str]:
    for args, what in ((K.CODESIGN_STRICT_ARGS, f"is not signed by openai (team {K.OPENAI_TEAM_ID}) with an apple anchor"),
                       (K.CODESIGN_NOTARIZED_ARGS, "is not notarized by apple")):
        run = runner([K.CODESIGN_PATH, *args, str(path)], K.NPM_PROBE_TIMEOUT_SECONDS, env)
        if run.timed_out or run.returncode != 0:
            return f"{path.name} {what}: {_tail(run.stderr) or 'codesign did not finish'}"
    return None


def _quarantined(path: Path, reader: Callable[[str], Optional[str]]) -> Optional[str]:
    try:
        flag = reader(str(path))
    except QuarantineUnreadable as exc:
        return f"{path.name} quarantine state could not be read: {exc}"
    return f"{path.name} carries a quarantine flag, so macos would ask about it" if flag is not None else None


def structure(info: Install) -> Optional[str]:
    if info.package_root is None or not (info.package_root / "bin" / K.NPM_ENTRY_FILE).is_file():
        return "the codex package or its entry file is missing"
    if info.native_dir is None:
        return "no native codex programs were found in the package"
    for name in K.REQUIRED_PROGRAMS:
        if not (info.native_dir / name).is_file():
            return f"{name} is missing from the package"
    return None


SOUND, DAMAGED, UNKNOWN = "sound", "damaged", "unknown"


def _unanswered(run: "BrewRun") -> bool:
    return run.timed_out or run.returncode == K.CANNOT_RUN_CODE or run.returncode < 0


def _says(text: str, version: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(version)}(?![\w.])", text) is not None


def _version_run(info: Install, node: Path, runner: Runner, env: Dict[str, str]) -> "BrewRun":
    assert info.package_root is not None
    return runner([str(node), str(info.package_root / "bin" / K.NPM_ENTRY_FILE), "--version"], K.NPM_PROBE_TIMEOUT_SECONDS, env)


def damage(info: Install, *, runner: Runner, env: Dict[str, str]) -> "tuple[str, Optional[str]]":
    reason = structure(info)
    if reason:
        return DAMAGED, reason
    version = install_kind.package_version(info)
    if not npm_version.is_exact_version(version):
        return DAMAGED, "the package.json of the codex package is missing or names no exact version"
    for path in programs_of(info):
        run = runner([K.CODESIGN_PATH, *K.CODESIGN_STRICT_ARGS, str(path)], K.NPM_PROBE_TIMEOUT_SECONDS, env)
        if _unanswered(run):
            return UNKNOWN, f"codesign could not finish for {path.name}: {_tail(run.stderr) or 'no answer'}"
        if run.returncode != 0:
            return DAMAGED, f"{path.name} is not validly signed by openai: {_tail(run.stderr)}"
    if info.bin_dir is None:
        return UNKNOWN, "there is no node beside this package to ask codex --version with"
    run = _version_run(info, info.bin_dir / "node", runner, env)
    if _unanswered(run):
        return UNKNOWN, f"codex --version did not finish: {_tail(run.stderr) or 'no answer'}"
    if run.returncode != 0 or not _says(run.stdout, str(version)):
        return DAMAGED, f"codex --version did not say {version}: {_tail(run.stdout or run.stderr) or 'no answer'}"
    return SOUND, None


def verify(info: Install, version: str, node: Path, *, runner: Runner, env: Dict[str, str],
           prober: Callable[[str], HandshakeResult] = probe_host,
           reader: Callable[[str], Optional[str]] = read_attribute) -> Optional[str]:
    reason = structure(info)
    if reason:
        return reason
    assert info.package_root is not None and info.native_dir is not None
    for path in programs_of(info):
        reason = _signature(path, runner, env) or _quarantined(path, reader)
        if reason:
            return reason
    run = _version_run(info, node, runner, env)
    if run.timed_out or run.returncode != 0 or not _says(run.stdout, version):
        return f"codex --version did not say {version}: {_tail(run.stdout or run.stderr) or 'no answer'}"
    host = info.native_dir / K.HOST_NAME if info.native_dir else None
    if host is not None and host.is_file() and not prober(str(host)).answered:
        return "the code mode host did not answer its first message"
    return None
