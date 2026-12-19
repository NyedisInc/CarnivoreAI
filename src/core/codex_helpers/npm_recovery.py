
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import structlog

from src.core.codex_helpers import alerts, install_kind, npm_activity, npm_safety, npm_verify, repair
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.install_kind import Install
from src.core.codex_helpers.npm_verify import Runner
from src.core.codex_helpers.repair_state import RepairState

logger = structlog.get_logger(__name__)

Damage = Callable[[Install], Tuple[str, Optional[str]]]

BUSY, UNKNOWN, FINISHED, RESTORED, FAILED, LOST = "busy", "unknown", "finished", "restored", "failed", "lost"


class PsFailed(OSError):
    pass


def process_start(pid: int) -> Optional[str]:
    try:
        done = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, check=False,
                              timeout=K.XATTR_TIMEOUT_SECONDS, cwd=K.NEUTRAL_CWD,
                              env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("codex_npm_ps_failed", pid=pid, error=str(exc))
        raise PsFailed(str(exc)) from exc
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def note_child(journal: Optional[RepairState], pid: int) -> None:
    entry = journal.pending_npm() if journal is not None else None
    if journal is None or entry is None:
        return
    try:
        started = process_start(pid) or ""
    except PsFailed:
        started = ""
    journal.begin_npm({**entry, "child_pid": str(pid), "child_started": started})


def child_alive(entry: dict, start_of: Callable[[int], Optional[str]] = process_start,
                now: Callable[[], float] = time.time) -> bool:
    try:
        pid = int(entry.get("child_pid") or 0)
    except ValueError:
        return False
    if pid <= 0:
        return False
    unknown = now() - npm_safety.journal_number(entry.get("at")) < K.CHILD_UNKNOWN_SECONDS
    started = entry.get("child_started") or ""
    try:
        seen = start_of(pid)
    except PsFailed:
        return unknown
    return unknown if not started and seen is not None else bool(started) and seen == started


def child_gone(entry: dict, start_of: Callable[[int], Optional[str]] = process_start) -> bool:
    pid, started = int(npm_safety.journal_number(entry.get("child_pid"))), entry.get("child_started") or ""
    if pid <= 0 or not started:
        return False
    try:
        return start_of(pid) != started
    except PsFailed:
        return False


def _settle_unknown(journal: RepairState, entry: dict, at: float, why: Optional[str]) -> str:
    passes = int(npm_safety.journal_number(entry.get("unknown_passes")))
    if passes and 0 <= at - npm_safety.journal_number(entry.get("unknown_at")) < K.RECOVERY_UNKNOWN_GAP_SECONDS:
        return UNKNOWN
    passes += 1
    logger.warning("codex_npm_recovery_unknown", package=entry["package_root"], passes=passes, why=why, backup=entry["backup"])
    if passes >= K.RECOVERY_UNKNOWN_PASSES:
        journal.end_npm()
        npm_safety.prune(Path(entry["backup"]).parent, journal, keep=K.UNPROVEN_BACKUPS_KEPT)
        return FINISHED
    journal.begin_npm({**entry, "unknown_passes": str(passes), "unknown_at": repr(at)})
    return UNKNOWN


def _judge(snap: npm_safety.Snapshot, damage: Damage) -> Tuple[str, Optional[str]]:
    if not snap.package_root.is_dir():
        return npm_verify.DAMAGED, "the package folder is missing"
    return damage(install_kind.from_package_root(snap.package_root))


def _put_back(journal: RepairState, snap: npm_safety.Snapshot, damage: Damage) -> str:
    verdicts: List[str] = []

    def still_damaged() -> bool:
        verdicts.append(_judge(snap, damage)[0])
        return verdicts[-1] == npm_verify.DAMAGED

    if npm_safety.restore(snap, journal, damaged=still_damaged):
        if verdicts[-1] == npm_verify.SOUND:
            alerts.resolve_npm_restore()
        return RESTORED
    if npm_safety.has_copy(snap) or not still_damaged():
        return FAILED
    logger.error("codex_npm_no_good_copy_left", package=str(snap.package_root), backup=str(snap.backup))
    journal.end_npm()
    return LOST


def _settle(journal: RepairState, entry: dict, snap: npm_safety.Snapshot, damage: Damage, at: float) -> str:
    verdict, why = _judge(snap, damage)
    if verdict == npm_verify.DAMAGED:
        return _put_back(journal, snap, damage)
    try:
        npm_safety.ensure_link(snap)
    except OSError as exc:
        logger.error("codex_npm_link_not_recreated", link=str(snap.link), error=str(exc))
        return FAILED
    if verdict == npm_verify.UNKNOWN:
        return _settle_unknown(journal, entry, at, why)
    npm_safety.finish(snap, journal)
    alerts.resolve_npm_restore()
    return FINISHED


def settle_held(journal: RepairState, damage: Damage, *, alive: Callable[[dict], bool] = child_alive,
                now: Callable[[], float] = time.time) -> Optional[str]:
    entry = journal.pending_npm()
    if entry is None:
        return None
    if alive(entry):
        return BUSY
    at, snap = now(), npm_safety.Snapshot.from_entry(entry)
    moving = npm_activity.in_motion(snap.package_root, at, own_npm_gone=child_gone(entry))
    if moving:
        logger.info("codex_npm_recovery_waits", package=str(snap.package_root), why=moving)
        if npm_safety.has_copy(snap) and _judge(snap, damage)[0] == npm_verify.DAMAGED:
            alerts.raise_npm_waiting(snap.version)
        return BUSY
    return _settle(journal, entry, snap, damage, at)


def recover_pending(journal: RepairState, damage: Damage, *, alive: Callable[[dict], bool] = child_alive,
                    now: Callable[[], float] = time.time) -> Optional[str]:
    entry = journal.pending_npm()
    if entry is None or alive(entry):
        return None if entry is None else BUSY
    anchor = install_kind.from_package_root(Path(entry["package_root"])).lock_anchor
    with repair.repair_lock(anchor) as held:
        if not held:
            return BUSY
        journal.refresh_npm()
        fresh = journal.pending_npm()
        if fresh is not None and fresh != entry:
            return BUSY
        return settle_held(journal, damage, alive=alive, now=now)


def restore_command(info: Install, version: Optional[str]) -> str:
    return f"npm install -g --prefix {info.prefix} {K.NPM_PACKAGE_NAME}@{version or 'latest'}"


def _damage_with(runner: Runner) -> Damage:
    env: Dict[str, str] = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/")}
    return lambda info: npm_verify.damage(info, runner=runner, env=env)


def close_alert_if_sound(binary: str, runner: Runner) -> None:
    if alerts.npm_restore_open() and _damage_with(runner)(install_kind.describe(binary))[0] == npm_verify.SOUND:
        alerts.resolve_npm_restore()


def recover(journal: RepairState, runner: Runner, *, lock_held: bool = False, now: Callable[[], float] = time.time) -> Optional[str]:
    damage = _damage_with(runner)

    if lock_held:
        journal.refresh_npm()
    entry = journal.pending_npm()
    outcome = settle_held(journal, damage, now=now) if lock_held else recover_pending(journal, damage, now=now)
    if outcome == BUSY and entry is not None and now() - npm_safety.journal_number(entry.get("at")) >= K.RECOVERY_STUCK_SECONDS \
            and child_alive(entry, now=now):
        alerts.raise_npm_stuck(str(entry.get("child_pid") or ""))
    if outcome in (FAILED, LOST) and entry is not None:
        info = install_kind.from_package_root(Path(entry["package_root"]))
        alerts.raise_npm_restore_failed(entry["version"] or None, restore_command(info, entry["version"] or None))
    return outcome


def refusal_while_unsettled(journal: Optional[RepairState], runner: Runner) -> Optional[str]:
    if journal is None or recover(journal, runner, lock_held=True) in (None, FINISHED, RESTORED, LOST):
        return None
    return "an earlier install is still being settled, so nothing was changed. try again in a few minutes"
