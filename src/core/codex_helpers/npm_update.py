
from __future__ import annotations

import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, Optional

import structlog

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import alerts, install_kind, npm_activity, npm_recovery, npm_safety, npm_verify, npm_version, repair, spawn_watch
from src.core.codex_helpers.handshake import HandshakeResult, probe_host
from src.core.codex_helpers.install_kind import Install
from src.core.codex_helpers.npm_verify import Runner
from src.core.codex_helpers.quarantine import read_attribute
from src.core.codex_helpers.repair_state import RepairState

if TYPE_CHECKING:
    from src.core.codex_helpers.update import BrewRun

logger = structlog.get_logger(__name__)

Prober = Callable[[str], HandshakeResult]
Reader = Callable[[str], Optional[str]]


@dataclass(frozen=True)
class InstallOutcome:

    ok: bool
    step: Optional[str] = None
    detail: Optional[str] = None
    rolled_back: Optional[bool] = None


def env_for(info: Install) -> Dict[str, str]:
    assert info.bin_dir is not None
    return {"PATH": f"{info.bin_dir}:/usr/bin:/bin", "HOME": os.environ.get("HOME", "/"), **dict(K.NPM_ENV)}


def latest_version(info: Install, runner: Runner) -> "tuple[Optional[str], Optional[str]]":
    reason = install_kind.unavailable_reason(info)
    if reason:
        return None, reason
    assert info.bin_dir is not None
    run = runner([str(info.bin_dir / "npm"), "view", K.NPM_PACKAGE_NAME, "version"], K.NPM_VIEW_TIMEOUT_SECONDS, env_for(info))
    if run.timed_out:
        return None, "npm view did not finish in time, so whether a newer codex exists is unknown"
    lines = (run.stdout or "").strip().splitlines()
    version = lines[-1].strip() if lines else ""
    if run.returncode == 0 and npm_version.is_exact_version(version):
        return version, None
    logger.warning("codex_npm_view_unusable", returncode=run.returncode, answer=version[:80])
    return None, (run.stderr or "").strip()[-K.BREW_DETAIL_CHARS:] or f"npm view gave no usable version ({version[:40] or 'nothing'})"


def _npm_install(info: Install, version: str, runner: Runner, prefix: Path) -> "BrewRun":
    assert info.bin_dir is not None
    argv = [str(info.bin_dir / "npm"), "install", "-g", *K.NPM_INSTALL_FLAGS, "--prefix", str(prefix), f"{K.NPM_PACKAGE_NAME}@{version}"]
    return runner(argv, K.NPM_INSTALL_TIMEOUT_SECONDS, env_for(info))


def _failed_text(run: "BrewRun") -> str:
    return "npm did not finish in time" if run.timed_out else ((run.stderr or run.stdout or "").strip()[-K.BREW_DETAIL_CHARS:]
                                                              or f"npm exited {run.returncode}")


def _stage(info: Install, version: str, *, runner: Runner, prober: Prober, reader: Reader,
           stage_root: Optional[str]) -> Optional[InstallOutcome]:
    stage = Path(tempfile.mkdtemp(prefix=K.STAGING_DIR_PREFIX, dir=stage_root))
    try:
        run = _npm_install(info, version, runner, stage)
        if run.timed_out or run.returncode != 0:
            return InstallOutcome(False, K.STEP_COPY, f"codex {version} could not be downloaded, nothing was changed: {_failed_text(run)}")
        staged = install_kind.describe(str(stage / "bin" / "codex"))
        if staged.kind != K.KIND_NPM:
            return InstallOutcome(False, K.STEP_COPY, f"the downloaded codex {version} has an unexpected layout, nothing was changed")
        why = npm_verify.verify(staged, version, info.bin_dir / "node", runner=runner, env=env_for(info), prober=prober, reader=reader)  # type: ignore[operator]
        if why:
            return InstallOutcome(False, K.STEP_PROBE, f"the downloaded codex {version} failed its checks, nothing was changed: {why}")
        return None
    finally:
        repair.remove_own_copy(stage, "npm_staging")


def _live_why(info: Install, version: str, node: Path, journal: Optional[RepairState], *, runner: Runner, prober: Prober,
              reader: Reader) -> Optional[str]:
    try:
        with spawn_watch.watching(lambda pid: npm_recovery.note_child(journal, pid)):
            run = _npm_install(info, version, runner, info.prefix)  # type: ignore[arg-type]
        if run.timed_out or run.returncode != 0:
            return f"npm could not install codex {version}: {_failed_text(run)}"
        found = npm_verify.verify(install_kind.from_package_root(info.package_root), version, node, runner=runner,  # type: ignore[arg-type]
                                  env=env_for(info), prober=prober, reader=reader)
        return f"the installed codex {version} failed its checks: {found}" if found else None
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.error("codex_npm_live_install_raised", version=version, error=str(exc), error_type=type(exc).__name__)
        return f"the install could not be completed ({type(exc).__name__}: {exc})"


def _go_live(info: Install, version: str, previous: Optional[str], snap: npm_safety.Snapshot, journal: Optional[RepairState],
             *, runner: Runner, prober: Prober, reader: Reader) -> InstallOutcome:
    why = _live_why(info, version, info.bin_dir / "node", journal, runner=runner, prober=prober, reader=reader)  # type: ignore[operator]
    if why is None:
        npm_safety.finish(snap, journal)
        alerts.resolve_npm_restore()
        logger.info("codex_npm_installed", version=version, previous=previous)
        return InstallOutcome(True)

    def damaged() -> bool:
        return npm_verify.damage(install_kind.from_package_root(snap.package_root), runner=runner, env=env_for(info))[0] == npm_verify.DAMAGED

    back = npm_safety.restore(snap, journal, damaged=damaged)
    logger.error("codex_npm_live_install_failed", version=version, previous=previous, restored=back, detail=why)
    if not back:
        alerts.raise_npm_restore_failed(previous, npm_recovery.restore_command(info, previous))
        return InstallOutcome(False, K.STEP_SWAP, f"{why}. the previous version could NOT be put back: run {npm_recovery.restore_command(info, previous)} in a terminal.", False)
    if previous == version:
        return InstallOutcome(False, K.STEP_SWAP, f"{why}. the reinstall did not help; the original install is back unchanged.", True)
    return InstallOutcome(False, K.STEP_SWAP, f"{why}. the previous version {previous or ''} was put back from the safety copy.", True)


def _changed_by_others(info: Install, before: npm_activity.Fingerprint, previous: Optional[str]) -> Optional[InstallOutcome]:
    assert info.package_root is not None
    if npm_activity.npm_sibling(info.package_root, time.time()) is not None:
        return InstallOutcome(False, K.STEP_CHANGED, "another npm is working on this codex install, so nothing was changed")
    now = npm_activity.fingerprint(install_kind.from_package_root(info.package_root))
    if now == before and (previous is None or now[0] == previous):
        return None
    return InstallOutcome(False, K.STEP_CHANGED, f"codex was changed by something else while the copy was being checked (now {now[0]}), so nothing was changed")


def install_exact(info: Install, version: str, previous: Optional[str], *, runner: Runner, prober: Prober = probe_host,
                  reader: Reader = read_attribute, stage_root: Optional[str] = None, journal: Optional[RepairState] = None,
                  copier: npm_safety.Copier = npm_safety.default_copier) -> InstallOutcome:
    if not npm_version.is_exact_version(version) or (previous is not None and not npm_version.is_exact_version(previous)):
        return InstallOutcome(False, K.STEP_COPY, "the version to install is not a plain version number, nothing was changed")
    reason = install_kind.unavailable_reason(info)
    if reason:
        return InstallOutcome(False, K.STEP_COPY, reason)
    assert info.package_root is not None
    beside = npm_activity.npm_sibling(info.package_root, time.time())
    if beside is not None:
        return InstallOutcome(False, K.STEP_CHANGED, f"the folder {beside.name} is beside codex, which npm leaves there while it works or when "
                              f"it was stopped partway, so nothing was changed. try again in {int(K.NPM_SIBLING_SECONDS // 60)} minutes")
    before = npm_activity.fingerprint(info)
    try:
        failed = _stage(info, version, runner=runner, prober=prober, reader=reader, stage_root=stage_root)
        if failed is not None:
            logger.warning("codex_npm_staging_failed", version=version, detail=failed.detail)
            return failed
        stopped = _changed_by_others(info, before, previous)
        if stopped is not None:
            logger.warning("codex_npm_changed_while_staging", version=version, detail=stopped.detail)
            return stopped
        snap = npm_safety.take(info, previous, version, journal, copier=copier)
    except npm_safety.SnapshotError as exc:
        return InstallOutcome(False, K.STEP_COPY, f"{exc}; nothing was changed")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.error("codex_npm_staging_raised", version=version, error=str(exc), error_type=type(exc).__name__)
        return InstallOutcome(False, K.STEP_COPY, f"the staged install could not be completed ({type(exc).__name__}), nothing was changed")
    return _go_live(info, version, previous, snap, journal, runner=runner, prober=prober, reader=reader)


def repair_install(binary: str, *, runner: Runner, prober: Prober = probe_host, reader: Reader = read_attribute,
                   start_prober: Callable[[str], bool] = repair.start_probe, stage_root: Optional[str] = None,
                   journal: Optional[RepairState] = None, copier: npm_safety.Copier = npm_safety.default_copier) -> repair.RepairResult:
    info = install_kind.describe(binary)
    if info.kind != K.KIND_NPM or info.package_root is None:
        return repair.RepairResult(K.REPAIR_NOT_CASK)
    folder = str(info.package_root)
    refusal = npm_recovery.refusal_while_unsettled(journal, runner)
    if refusal:
        return repair.RepairResult(K.REPAIR_SKIPPED, step=K.STEP_UNSETTLED, folder=folder, detail=refusal)
    info = install_kind.from_package_root(info.package_root)
    version = install_kind.package_version(info)
    if version is None or not npm_version.is_exact_version(version):
        return repair.RepairResult(K.REPAIR_FAILED, step=K.STEP_COPY, folder=folder, detail="the installed codex version could not be read")
    if all(start_prober(str(p)) for p in npm_verify.starters_of(info)):
        return repair.RepairResult(K.REPAIR_SKIPPED, step=K.STEP_ORIGINAL_ANSWERS, folder=folder,
                                   detail="every program answered --help, so the stall was transient")
    outcome = install_exact(info, version, version, runner=runner, prober=prober, reader=reader, stage_root=stage_root,
                            journal=journal, copier=copier)
    if outcome.ok:
        return repair.RepairResult(K.REPAIR_REPAIRED, folder=folder)
    if outcome.step == K.STEP_CHANGED:
        return repair.RepairResult(K.REPAIR_SKIPPED, step=outcome.step, folder=folder, detail=outcome.detail)
    return repair.RepairResult(K.REPAIR_FAILED, step=outcome.step, folder=folder, detail=outcome.detail)
