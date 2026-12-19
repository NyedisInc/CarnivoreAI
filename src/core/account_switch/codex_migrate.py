
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

import structlog

from src.core.attention import codex_gather, codex_pane_home, codex_read_cache

logger = structlog.get_logger()

MIGRATED_ARCHIVE_DIR = "migrated_sessions"


def _real(home: str) -> str:
    return os.path.realpath(os.path.expanduser(home))


def _invalidate_caches() -> None:
    codex_read_cache.clear()
    codex_pane_home.clear_cache()


def _relative_sessions_path(source_real: str, rollout_path: str) -> Path:
    sessions_root = Path(source_real) / "sessions"
    resolved = Path(os.path.realpath(rollout_path))
    try:
        return resolved.relative_to(sessions_root)
    except ValueError:
        return Path(resolved.name)


def _clone_or_copy(src: Path, dst_tmp: Path) -> bool:
    if sys.platform == "darwin":
        try:
            subprocess.run(
                ["/bin/cp", "-c", os.fspath(src), os.fspath(dst_tmp)],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
            return True
        except (OSError, subprocess.SubprocessError):
            try:
                dst_tmp.unlink(missing_ok=True)
            except OSError:
                pass
    shutil.copy2(src, dst_tmp)
    return False


def migrate_rollout(source_home: str, target_home: str, thread_uuid: str) -> Optional[Path]:
    tid = (thread_uuid or "").strip()
    if not tid or not source_home or not target_home:
        return None
    source_real = _real(source_home)
    target_real = _real(target_home)
    if not os.path.isdir(target_real):
        logger.warning("codex_rollout_migrate_target_missing", thread_uuid=tid)
        return None
    if source_real == target_real:
        existing = codex_gather.rollout_path_for(target_real, tid)
        return Path(existing) if existing and os.path.isfile(existing) else None

    src_found = codex_gather.rollout_path_in_sessions(source_real, tid) or codex_gather.rollout_path_for(source_real, tid)
    if not src_found or not os.path.isfile(src_found):
        target_existing = codex_gather.rollout_path_in_sessions(target_real, tid)
        if target_existing and os.path.isfile(target_existing):
            return Path(target_existing)
        logger.warning("codex_rollout_migrate_source_missing", thread_uuid=tid)
        return None

    src = Path(os.path.realpath(src_found))
    rel = _relative_sessions_path(source_real, os.fspath(src))
    dst = Path(target_real) / "sessions" / rel
    try:
        src_stat = src.stat()
        if dst.is_file():
            dst_stat = dst.stat()
            if dst_stat.st_size >= src_stat.st_size and dst_stat.st_mtime_ns >= src_stat.st_mtime_ns:
                return dst
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.parent / f".{dst.name}.{os.getpid()}.tmp"
        try:
            cloned = _clone_or_copy(src, tmp)
            os.replace(tmp, dst)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    except OSError as exc:
        logger.warning("codex_rollout_migrate_failed", thread_uuid=tid, error=type(exc).__name__)
        return None

    _invalidate_caches()
    logger.info("codex_rollout_migrated", thread_uuid=tid, bytes=src_stat.st_size, cloned=cloned)
    return dst


def archive_source_rollout(source_home: str, target_home: str, thread_uuid: str) -> bool:
    tid = (thread_uuid or "").strip()
    if not tid or not source_home or not target_home:
        return False
    source_real = _real(source_home)
    target_real = _real(target_home)
    if source_real == target_real:
        return False
    target_found = codex_gather.rollout_path_in_sessions(target_real, tid)
    if not target_found or not os.path.isfile(target_found):
        return False
    try:
        target_stat = os.stat(target_found)
        if target_stat.st_size <= 0:
            return False
    except OSError:
        return False

    src_found = codex_gather.rollout_path_in_sessions(source_real, tid)
    if not src_found or not os.path.isfile(src_found):
        return False
    try:
        src_stat = os.stat(src_found)
        if (src_stat.st_dev, src_stat.st_ino) == (target_stat.st_dev, target_stat.st_ino):
            return False
        rel = _relative_sessions_path(source_real, src_found)
        archive_dst = Path(source_real) / MIGRATED_ARCHIVE_DIR / rel
        archive_dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src_found, archive_dst)
    except OSError as exc:
        logger.warning("codex_rollout_archive_failed", thread_uuid=tid, error=type(exc).__name__)
        return False

    _invalidate_caches()
    logger.info("codex_rollout_source_archived", thread_uuid=tid)
    return True
