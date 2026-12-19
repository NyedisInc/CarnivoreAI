
from __future__ import annotations

import contextlib
import ctypes
import fcntl
import filecmp
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional, Tuple

import structlog

from src.core.codex_helpers import constants as K
from src.core.codex_helpers.probe_child import stop_child
from src.core.codex_helpers.repair_state import RepairState

logger = structlog.get_logger(__name__)

Prober = Callable[[str], bool]
Copier = Callable[[str, str], None]


@dataclass(frozen=True)
class RepairResult:

    outcome: str
    step: Optional[str] = None
    folder: Optional[str] = None
    kept_at: Optional[str] = None
    failed_copy_at: Optional[str] = None
    detail: Optional[str] = None
    restored: Optional[bool] = None
    did_not_hold: bool = False
    gave_up: bool = False

    @classmethod
    def from_dict(cls, raw: dict) -> "RepairResult":
        return cls(outcome=str(raw.get("outcome", K.REPAIR_FAILED)), step=raw.get("step"), folder=raw.get("folder"),
                   kept_at=raw.get("kept_at"), failed_copy_at=raw.get("failed_copy_at"), detail=raw.get("detail"),
                   restored=raw.get("restored"), did_not_hold=bool(raw.get("did_not_hold", False)), gave_up=bool(raw.get("gave_up", False)))

    def to_dict(self) -> dict:
        return {"outcome": self.outcome, "step": self.step, "folder": self.folder, "kept_at": self.kept_at,
                "failed_copy_at": self.failed_copy_at, "detail": self.detail, "restored": self.restored,
                "did_not_hold": self.did_not_hold, "gave_up": self.gave_up}


def cask_bin_folder(binary: str) -> Optional[Path]:
    parts = Path(os.path.realpath(binary)).parts
    if len(parts) < 6 or parts[-2] != K.CASK_BIN_DIR or parts[-4] != K.CASK_NAME or parts[-5] != K.CASK_ROOT_DIR:
        return None
    return Path(*parts[:-1])


def copy_tree(src: str, dst: str) -> None:
    shutil.copytree(src, dst, symlinks=True, copy_function=shutil.copy2)


def _files_identical(src: Path, dst: Path) -> bool:
    for root, _dirs, files in os.walk(src):
        for name in files:
            original = Path(root) / name
            copy = dst / original.relative_to(src)
            if original.is_symlink():
                if not copy.is_symlink() or os.readlink(original) != os.readlink(copy):
                    return False
            elif not copy.is_file() or not filecmp.cmp(original, copy, shallow=False):
                return False
    return True


def start_probe(path: str, timeout: float = K.HELPER_PROBE_TIMEOUT_SECONDS) -> bool:
    try:
        proc = subprocess.Popen([path, *K.HELPER_PROBE_ARGS], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/")},
                                start_new_session=True)
    except OSError as exc:
        logger.warning("codex_repair_probe_spawn_failed", path=path, error=str(exc))
        return False
    try:
        proc.wait(timeout=timeout)
        return True
    except subprocess.TimeoutExpired:
        logger.warning("codex_repair_probe_timeout", path=path, timeout=timeout)
        return False
    finally:
        if proc.poll() is None:
            stop_child(proc)


def _utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc)


def stamp_text(moment: datetime) -> str:
    return _utc(moment).strftime(K.STAMP_FORMAT_UTC)


def stamp_time(text: str) -> Optional[datetime]:
    try:
        return datetime.strptime(text, K.STAMP_FORMAT_UTC).replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    try:
        return _utc(datetime.strptime(text, K.STAMP_FORMAT))
    except ValueError:
        return None


def _stamp(clock: Callable[[], datetime]) -> str:
    return stamp_text(clock())


def _exchange(first: Path, second: Path) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        function = ctypes.CDLL(None, use_errno=True).renamex_np
        function.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        function.restype = ctypes.c_int
    except (OSError, AttributeError) as exc:
        logger.info("codex_repair_exchange_unavailable", error=str(exc))
        return False
    if function(os.fsencode(first), os.fsencode(second), K.RENAME_SWAP_FLAG) == 0:
        return True
    logger.info("codex_repair_exchange_refused", errno=ctypes.get_errno())
    return False


def remove_own_copy(path: Path, why: str) -> None:
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        logger.warning("codex_repair_own_copy_not_removed", path=str(path), why=why, error=str(exc))


def _fail(step: str, folder: Path, detail: str, fresh: Optional[Path] = None, **more: object) -> RepairResult:
    logger.warning("codex_repair_failed", step=step, folder=str(folder), detail=detail)
    if fresh is not None:
        remove_own_copy(fresh, step)
    return RepairResult(K.REPAIR_FAILED, step=step, folder=str(folder), detail=detail, **more)  # type: ignore[arg-type]


def _swap_in(folder: Path, fresh: Path, aside: Path) -> Optional[Tuple[str, bool]]:
    if _exchange(folder, fresh):
        try:
            os.rename(fresh, aside)
        except OSError as exc:
            if _exchange(folder, fresh):
                return f"could not name the old folder aside: {exc}", False
            return f"could not name the old folder aside ({exc}); the original is at {fresh}, rename it back to {folder}", True
        return None
    try:
        os.rename(folder, aside)
    except OSError as exc:
        return f"could not move the old folder aside: {exc}", False
    try:
        os.rename(fresh, folder)
    except OSError as exc:
        try:
            os.rename(aside, folder)
        except OSError as back:
            return f"could not move the copy into place ({exc}) nor put the original back ({back}); rename {aside} to {folder}", True
        return f"could not move the copy into place: {exc}", False
    return None


def _original_hangs(folder: Path, prober: Prober) -> bool:
    return any(not prober(str(folder / name)) for name in sorted(os.listdir(folder)) if (folder / name).is_file())


def repair_install(binary: str, *, prober: Prober = start_probe, copier: Copier = copy_tree,
                   monotonic: Callable[[], float] = time.monotonic, clock: Callable[[], datetime] = datetime.now,
                   journal: Optional[RepairState] = None) -> RepairResult:
    folder = cask_bin_folder(binary)
    if folder is None:
        return RepairResult(K.REPAIR_NOT_CASK)
    started = monotonic()
    stamp = _stamp(clock)
    fresh = folder.with_name(folder.name + K.FRESH_INFIX + stamp)
    aside = folder.with_name(folder.name + K.STUCK_INFIX + stamp)

    def out_of_time() -> bool:
        return monotonic() - started > K.REPAIR_TOTAL_SECONDS

    logger.info("codex_repair_start", folder=str(folder), fresh=str(fresh))
    try:
        if not _original_hangs(folder, prober):
            logger.info("codex_repair_skipped_originals_answer", folder=str(folder))
            return RepairResult(K.REPAIR_SKIPPED, step=K.STEP_ORIGINAL_ANSWERS, folder=str(folder),
                                detail="every helper answered --help, so the stall was transient")
        copier(str(folder), str(fresh))
        if not _files_identical(folder, fresh):
            return _fail(K.STEP_COMPARE, folder, "a copied file differs from the original", fresh)
        for name in sorted(os.listdir(fresh)):
            if out_of_time():
                return _fail(K.STEP_TIMEOUT, folder, "repair time bound reached before the swap", fresh)
            if (fresh / name).is_file() and not prober(str(fresh / name)):
                return _fail(K.STEP_PROBE, folder, f"{name} did not start in the fresh copy", fresh)
    except (OSError, shutil.Error) as exc:
        return _fail(K.STEP_COPY, folder, str(exc), fresh)
    if out_of_time():
        return _fail(K.STEP_TIMEOUT, folder, "repair time bound reached before the swap", fresh)
    if journal is not None:
        journal.begin_swap(str(folder), str(aside))
    failure = _swap_in(folder, fresh, aside)
    if failure is not None:
        problem, displaced = failure
        if displaced:
            return _fail(K.STEP_SWAP, folder, problem)
        if journal is not None:
            journal.end_swap()
        return _fail(K.STEP_SWAP, folder, problem, fresh)
    logger.info("codex_repair_swapped", folder=str(folder), kept_at=str(aside))
    return RepairResult(K.REPAIR_REPAIRED, folder=str(folder), kept_at=str(aside))


def restore(result: RepairResult, clock: Callable[[], datetime] = datetime.now,
            journal: Optional[RepairState] = None) -> bool:
    if result.outcome != K.REPAIR_REPAIRED or not result.folder or not result.kept_at:
        return False
    folder, aside = Path(result.folder), Path(result.kept_at)
    own_copy = aside
    try:
        if _exchange(folder, aside):
            pass
        else:
            own_copy = folder.with_name(folder.name + K.FAILED_INFIX + _stamp(clock))
            os.rename(folder, own_copy)
            try:
                os.rename(aside, folder)
            except OSError:
                os.rename(own_copy, folder)
                raise
    except OSError as exc:
        logger.error("codex_repair_restore_failed", folder=str(folder), kept_at=str(aside), error=str(exc))
        return False
    remove_own_copy(own_copy, "restored")
    if journal is not None:
        journal.end_swap()
    logger.info("codex_repair_restored", folder=str(folder))
    return True


def recover(folder: Path) -> bool:
    if folder.exists():
        return False
    try:
        stuck = [p for p in folder.parent.glob(folder.name + K.STUCK_INFIX + "*") if p.is_dir()]
    except OSError as exc:
        logger.warning("codex_repair_recover_unreadable", folder=str(folder), error=str(exc))
        return False
    if len(stuck) != 1:
        logger.warning("codex_repair_recover_doubt", folder=str(folder), candidates=len(stuck))
        return False
    try:
        os.rename(stuck[0], folder)
    except OSError as exc:
        logger.error("codex_repair_recover_failed", folder=str(folder), stuck=str(stuck[0]), error=str(exc))
        return False
    logger.warning("codex_repair_recovered", folder=str(folder), from_=str(stuck[0]))
    return True


def recover_journal(journal: RepairState) -> bool:
    pending = journal.pending_swap()
    if not pending or not isinstance(pending.get("folder"), str) or not isinstance(pending.get("aside"), str):
        return False
    folder, aside = Path(pending["folder"]), Path(pending["aside"])
    changed = False
    with repair_lock(folder) as held:
        if not held:
            return False
        try:
            if not folder.exists():
                changed = (os.rename(aside, folder) is None) if aside.is_dir() else recover(folder)
            elif not aside.exists():
                leftover = aside.with_name(aside.name.replace(K.STUCK_INFIX, K.FRESH_INFIX, 1))
                if leftover.is_dir():
                    os.rename(leftover, aside)
                    changed = True
        except OSError as exc:
            logger.error("codex_repair_journal_recovery_failed", folder=str(folder), error=str(exc))
            return False
    journal.end_swap()
    if changed:
        logger.warning("codex_repair_journal_recovered", folder=str(folder))
    return changed


@contextlib.contextmanager
def repair_lock(folder: Optional[Path]) -> Iterator[bool]:
    if folder is None:
        yield True
        return
    try:
        handle = open(folder.parent / K.REPAIR_LOCK_FILE, "a+")
    except OSError as exc:
        logger.warning("codex_repair_lock_unusable", folder=str(folder), error=str(exc))
        yield False
        return
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            logger.info("codex_repair_lock_busy", folder=str(folder))
            yield False
            return
        yield True
    finally:
        handle.close()


def _stamp_age(name: str, prefix: str, now: datetime) -> Optional[float]:
    moment = stamp_time(name[len(prefix):])
    return None if moment is None else (_utc(now) - moment).total_seconds()


def _journaled(journal: Optional[RepairState]) -> set:
    pending = journal.pending_swap() if journal is not None else None
    if not pending:
        return set()
    aside = str(pending.get("aside", ""))
    return {str(pending.get("folder", "")), aside, aside.replace(K.STUCK_INFIX, K.FRESH_INFIX, 1)}


def clean_orphans(binary: str, *, now: Callable[[], datetime] = datetime.now, journal: Optional[RepairState] = None) -> int:
    folder = cask_bin_folder(binary)
    if folder is None:
        return 0
    prefix, skip, removed = folder.name + K.FRESH_INFIX, _journaled(journal), 0
    try:
        for path in folder.parent.glob(prefix + "*"):
            age = _stamp_age(path.name, prefix, now())
            if path.is_dir() and str(path) not in skip and age is not None and age > K.REPAIR_TOTAL_SECONDS:
                remove_own_copy(path, "orphan")
                removed += 1
    except OSError as exc:
        logger.warning("codex_repair_orphan_scan_failed", folder=str(folder), error=str(exc))
    return removed
