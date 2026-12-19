
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import structlog

from src.core.app_alerts import constants as AK
from src.core.app_alerts import service
from src.core.codex_helpers import constants as K
from src.core.codex_helpers import alerts, install_kind, npm_recovery, npm_safety, npm_update, npm_verify, npm_version, repair, runtime, spawn_watch
from src.core.codex_helpers.handshake import probe_host
from src.core.codex_helpers.quarantine import read_attribute
from src.core.codex_helpers.repair_state import RepairState

logger = structlog.get_logger(__name__)

NOT_APPLICABLE = "not_applicable"
UPDATED = "updated"
CURRENT = "current"
FAILED = "failed"


class UpdateBusy(RuntimeError):
    pass


@dataclass(frozen=True)
class BrewRun:

    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


Runner = Callable[[List[str], float, Dict[str, str]], BrewRun]


@dataclass(frozen=True)
class UpdateStatus:

    applicable: bool
    update_available: Optional[bool] = None
    installed: Optional[str] = None
    latest: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return {"applicable": self.applicable, "update_available": self.update_available, "installed": self.installed,
                "latest": self.latest, "error": self.error}


@dataclass(frozen=True)
class UpgradeResult:

    outcome: str
    old_version: Optional[str] = None
    new_version: Optional[str] = None
    repaired: bool = False
    kept_at: Optional[str] = None
    verdict: Optional[str] = None
    detail: Optional[str] = None
    restart_open_sessions: bool = False
    approval_pending: Tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {"outcome": self.outcome, "old_version": self.old_version, "new_version": self.new_version,
                "repaired": self.repaired, "kept_at": self.kept_at, "verdict": self.verdict, "detail": self.detail,
                "restart_open_sessions": self.restart_open_sessions,
                "approval_pending": list(self.approval_pending)}


_upgrade_lock = threading.Lock()
_cache_lock = threading.Lock()


@dataclass(frozen=True)
class _Answer:

    key: str
    at: float
    status: UpdateStatus
    package_root: Optional[Path] = None

    def usable(self, key: Optional[str], monotonic: Callable[[], float]) -> bool:
        return (self.key == key and monotonic() - self.at < K.UPDATE_CACHE_SECONDS
                and (self.package_root is None or install_kind.version_of_package(self.package_root) == self.status.installed))


_cache: Optional[_Answer] = None

_said: Dict[str, tuple] = {}


def reset() -> None:
    global _cache
    with _cache_lock:
        _cache = None
        _said.clear()


def _default_runner(argv: List[str], timeout: float, env: Dict[str, str]) -> BrewRun:
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                                text=True, start_new_session=True, cwd=K.NEUTRAL_CWD)
    except OSError as exc:
        return BrewRun(127, "", str(exc))
    spawn_watch.notify(proc.pid)
    try:
        out, err = proc.communicate(timeout=timeout)
        return BrewRun(proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        return _stop_brew(proc)


def _stop_brew(proc: "subprocess.Popen[str]") -> BrewRun:
    for sig, grace in ((signal.SIGTERM, K.BREW_TERM_GRACE_SECONDS), (signal.SIGKILL, K.REAP_TIMEOUT_SECONDS)):
        try:
            os.killpg(proc.pid, sig)
        except OSError as exc:
            logger.debug("codex_update_signal_failed", pid=proc.pid, signal=int(sig), error=str(exc))
        try:
            out, err = proc.communicate(timeout=grace)
            return BrewRun(-1, out or "", err or "", timed_out=True)
        except subprocess.TimeoutExpired:
            logger.warning("codex_update_brew_ignored_signal", pid=proc.pid, signal=int(sig))
    return BrewRun(-1, "", "", timed_out=True)


def _brew_env(prefix: Path) -> Dict[str, str]:
    return {"PATH": f"{prefix / 'bin'}:/usr/bin:/bin", "HOME": os.environ.get("HOME", "/"),
            "HOMEBREW_NO_ANALYTICS": "1", "HOMEBREW_NO_ENV_HINTS": "1",
            "HOMEBREW_AUTO_UPDATE_SECS": str(K.BREW_AUTO_UPDATE_SECONDS)}


def _context(binary: Optional[str]) -> Optional[Tuple[Path, Path]]:
    folder = repair.cask_bin_folder(binary) if binary else None
    if folder is None:
        return None
    prefix = folder.parents[3]
    brew = prefix / "bin" / "brew"
    return (brew, folder) if brew.is_file() else None


def _tail(text: str) -> str:
    return text.strip()[-K.BREW_DETAIL_CHARS:]


def _progress_free(text: str) -> str:
    return _tail("\n".join(line for line in text.splitlines() if not line.startswith("==>")))


def _parse_outdated(run: BrewRun, installed: str) -> UpdateStatus:
    if run.timed_out:
        return UpdateStatus(True, installed=installed, error="brew outdated did not finish in time, so whether a newer codex exists is unknown")
    try:
        body = json.loads(run.stdout)
        casks = body["casks"]
        if not isinstance(casks, list):
            raise TypeError(f"casks is a {type(casks).__name__}")
    except (ValueError, TypeError, KeyError) as exc:
        detail = _progress_free(run.stderr) or f"brew outdated exited {run.returncode} with no readable answer ({type(exc).__name__})"
        return UpdateStatus(True, installed=installed, error=detail)
    mine = next((c for c in casks if isinstance(c, dict) and c.get("name") == K.CASK_NAME), None)
    latest = str(mine["current_version"]) if mine and mine.get("current_version") else None
    return UpdateStatus(True, update_available=latest is not None, installed=installed, latest=latest)


def _cache_key(binary: Optional[str]) -> Optional[str]:
    info = install_kind.describe(binary)
    if info.kind == K.KIND_NPM:
        return info.cache_key
    context = _context(binary)
    return str(context[1]) if context is not None else None


def cached_latest(binary: Optional[str], *, key: Optional[str] = None,
                  monotonic: Callable[[], float] = time.monotonic) -> Optional[str]:
    key = key or _cache_key(binary)
    with _cache_lock:
        answer = _cache
    if answer is None or key is None or not answer.usable(key, monotonic):
        return None
    return answer.status.latest if answer.status.update_available else None


def _npm_status(info: install_kind.Install, runner: Runner) -> UpdateStatus:
    installed = install_kind.package_version(info)
    latest, error = npm_update.latest_version(info, runner)
    if latest is None or installed is None:
        return UpdateStatus(True, installed=installed, error=error or "the installed codex version could not be read")
    newer = npm_version.is_newer(latest, installed)
    return UpdateStatus(True, update_available=newer, installed=installed, latest=latest if newer else None)


def status(binary: Optional[str], *, runner: Optional[Runner] = None, force: bool = False,
           monotonic: Callable[[], float] = time.monotonic) -> UpdateStatus:
    global _cache
    info = install_kind.describe(binary)
    context = _context(binary) if info.kind == K.KIND_CASK else None
    if info.kind == K.KIND_NPM:
        reason = install_kind.unavailable_reason(info)
        if reason:
            return UpdateStatus(False, error=reason)
    elif context is None:
        return UpdateStatus(False)
    key = _cache_key(binary)
    with _cache_lock:
        answer = _cache
    if answer is not None and not force and answer.usable(key, monotonic):
        return answer.status
    if context is None:
        result = _npm_status(info, runner or _default_runner)
    else:
        brew, folder = context
        argv = [str(brew), "outdated", "--cask", "--json=v2", K.CASK_NAME]
        result = _parse_outdated((runner or _default_runner)(argv, K.UPDATE_CHECK_TIMEOUT_SECONDS, _brew_env(brew.parents[1])),
                                 folder.parent.name)
    if result.error:
        logger.warning("codex_update_check_failed", error=result.error)
    else:
        with _cache_lock:
            _cache = _Answer(str(key), monotonic(), result, info.package_root)
    return result


def _npm_install_newest(binary: Optional[str], info: install_kind.Install, runner: Runner, prober: Callable,
                        reader: Callable, stage_root: Optional[str],
                        copier: Callable = npm_safety.default_copier) -> Tuple[Optional[UpgradeResult], Optional[str], bool]:
    reason = install_kind.unavailable_reason(info)
    if reason:
        return UpgradeResult(NOT_APPLICABLE, detail=reason), None, False
    old = install_kind.package_version(info)
    with repair.repair_lock(info.lock_anchor) as held:
        if not held:
            return UpgradeResult(FAILED, old_version=old, new_version=old,
                                 detail="another carnivore on this computer is working on this codex install"), old, False
        journal = runtime.journal()
        journal.refresh_npm()
        pending = journal.pending_npm()
        refusal = npm_recovery.refusal_while_unsettled(journal, runner)
        if pending is not None and journal.pending_npm() is None:
            runtime.forget_checks()
        if refusal or info.package_root is None:
            return UpgradeResult(FAILED, old_version=old, new_version=old, detail=refusal), old, False
        info = install_kind.from_package_root(info.package_root)
        old = install_kind.package_version(info)
        latest, error = npm_update.latest_version(info, runner)
        if latest is None:
            return UpgradeResult(FAILED, old_version=old, new_version=old, detail=error), old, False
        if old is not None and not npm_version.is_newer(latest, old) \
                and npm_verify.damage(info, runner=runner, env=npm_update.env_for(info))[0] != npm_verify.DAMAGED:
            return None, old, False
        done = npm_update.install_exact(info, latest, old, runner=runner, prober=prober, reader=reader, stage_root=stage_root,
                                        journal=journal, copier=copier)
        if not done.ok:
            if done.rolled_back is not None:
                runtime.forget_checks()
            return UpgradeResult(FAILED, old_version=old, new_version=old, detail=done.detail), old, False
    return None, old, True


def upgrade(binary: Optional[str], *, runner: Optional[Runner] = None, prober: Callable = probe_host,
            reader: Callable = read_attribute, stage_root: Optional[str] = None,
            copier: Callable = npm_safety.default_copier) -> UpgradeResult:
    info = install_kind.describe(binary)
    if info.kind == K.KIND_NPM:
        if not _upgrade_lock.acquire(blocking=False):
            raise UpdateBusy("a codex upgrade is already running")
        try:
            early, old, installed = _npm_install_newest(binary, info, runner or _default_runner, prober, reader, stage_root, copier)
            return early if early is not None else _after_upgrade(binary, old or "unknown", installed=installed)
        finally:
            _upgrade_lock.release()
    context = _context(binary)
    if context is None:
        return UpgradeResult(NOT_APPLICABLE)
    if not _upgrade_lock.acquire(blocking=False):
        raise UpdateBusy("a codex upgrade is already running")
    try:
        brew, folder = context
        old = folder.parent.name
        logger.info("codex_upgrade_start", installed=old)
        run = (runner or _default_runner)([str(brew), "upgrade", "--cask", K.CASK_NAME], K.UPGRADE_TIMEOUT_SECONDS,
                                          _brew_env(brew.parents[1]))
        if run.timed_out or run.returncode != 0:
            detail = (_tail(run.stderr or run.stdout) if not run.timed_out else "") or (
                "the update did not finish in time and brew was stopped; the install may have changed. run the codex helper "
                "check (codex_helpers_check, or re-check on the helpers alert) to see where it stands")
            logger.warning("codex_upgrade_failed", installed=old, timed_out=run.timed_out, detail=detail)
            return UpgradeResult(FAILED, old_version=old, new_version=old, detail=detail)
        return _after_upgrade(binary, old)
    finally:
        _upgrade_lock.release()


def _after_upgrade(binary: Optional[str], old: str, *, installed: bool = False) -> UpgradeResult:
    reset()
    check = runtime.check_now(force=True)
    folder = repair.cask_bin_folder(binary) if binary else None
    npm_version = install_kind.package_version(install_kind.describe(binary))
    new = folder.parent.name if folder else (npm_version or (check.version_label if check else old))
    service.resolve_prefix(K.UPDATE_KEY_PREFIX)
    fix = check.repair if check else None
    changed = installed or new != old
    logger.info("codex_upgrade_done", old=old, new=new, installed=changed, verdict=check.verdict if check else None,
                repaired=bool(fix and fix.outcome == K.REPAIR_REPAIRED))
    return UpgradeResult(UPDATED if changed else CURRENT, old_version=old, new_version=new,
                         repaired=bool(fix and fix.outcome == K.REPAIR_REPAIRED), kept_at=fix.kept_at if fix else None,
                         verdict=check.verdict if check else None, restart_open_sessions=changed,
                         approval_pending=tuple(check.approval_pending) if check else ())


def installed_seen(version: Optional[str]) -> None:
    if not version:
        return
    if service.resolve_prefix(K.UPDATE_KEY_PREFIX, only=lambda offered: not npm_version.is_newer(offered, version)):
        _said.pop("update", None)


def refresh_notice(*, runner: Optional[Runner] = None) -> None:
    binary = runtime.installed_binary()
    if binary is None:
        return
    found = status(binary, runner=runner)
    if found.update_available and found.latest:
        said = (found.latest, found.installed)
        if _said.get("update") != said:
            _said["update"] = said
            service.resolve_prefix(K.UPDATE_KEY_PREFIX, keep=K.UPDATE_KEY_PREFIX + found.latest)
            service.raise_alert(K.UPDATE_KEY_PREFIX + found.latest, source=K.ALERT_SOURCE, severity=AK.SEV_INFO,
                                auto_resolve=True, title_key=K.UPDATE_TITLE_KEY, detail_key=K.UPDATE_DETAIL_KEY,
                                params={"version": found.latest, "installed": found.installed or "", "agent": "codex",
                                        "notify_variant": K.UPDATE_NOTIFY_VARIANT})
    elif found.update_available is False:
        _said.pop("update", None)
        service.resolve_prefix(K.UPDATE_KEY_PREFIX)
    _refresh_stall_alert(found)


def _refresh_stall_alert(found: UpdateStatus) -> None:
    check = runtime.latest()
    if not (found.update_available and check is not None and check.failing and check.repair
            and (check.repair.did_not_hold or check.repair.gave_up)):
        return
    said = (alerts.detail_key_for(check), found.latest)
    if _said.get("stall") != said:
        _said["stall"] = said
        alerts.raise_for(check)


def reinstall_same_version(binary: str, journal: Optional[RepairState] = None) -> repair.RepairResult:
    return npm_update.repair_install(binary, runner=_default_runner, journal=journal)


def close_npm_alert_if_sound(binary: str) -> None:
    npm_recovery.close_alert_if_sound(binary, _default_runner)


def recover_npm_install(journal: RepairState, *, runner: Optional[Runner] = None,
                        now: Callable[[], float] = time.time) -> Optional[str]:
    return npm_recovery.recover(journal, runner or _default_runner, now=now)
