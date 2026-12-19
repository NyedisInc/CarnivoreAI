
from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Set

import structlog

from src.config import settings
from src.core.session_rotate import handoff as handoff_mod
from src.core.session_rotate.ports import SEND_POINTER, SendRefused

logger = structlog.get_logger()

INFLIGHT_DIR = "rotate-inflight"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_boot_tasks: "Set[asyncio.Task[List[str]]]" = set()


@dataclass(frozen=True)
class InflightRecord:

    job_id: str
    session_id: str
    tmux_name: str
    session_uuid: Optional[str]
    handoff_path: str
    old_conversation_id: str
    old_transcript: Optional[str]
    marker: str
    started_at: float

    @classmethod
    def from_dict(cls, raw: dict) -> Optional["InflightRecord"]:
        try:
            job_id = str(raw["job_id"])
            if not _SAFE_ID.match(job_id):
                return None
            return cls(
                job_id=job_id,
                session_id=str(raw.get("session_id") or ""),
                tmux_name=str(raw.get("tmux_name") or ""),
                session_uuid=str(raw["session_uuid"]) if raw.get("session_uuid") else None,
                handoff_path=str(raw["handoff_path"]),
                old_conversation_id=str(raw.get("old_conversation_id") or ""),
                old_transcript=str(raw["old_transcript"]) if raw.get("old_transcript") else None,
                marker=str(raw.get("marker") or f"rotation {job_id[:8]}"),
                started_at=float(raw.get("started_at") or 0.0),
            )
        except (KeyError, TypeError, ValueError):
            return None


def journal_dir(state_dir: Optional[Path] = None) -> Path:
    base = Path(state_dir) if state_dir is not None else settings.get_state_dir()
    return base / INFLIGHT_DIR


class InvalidRotationJobIdError(ValueError):
    pass


def _record_path(job_id: str, state_dir: Optional[Path] = None) -> Path:
    if not _SAFE_ID.match(job_id):
        raise InvalidRotationJobIdError(f"invalid rotation job_id for journal: {job_id!r}")
    return journal_dir(state_dir) / f"{job_id}.json"


def write_record(record: InflightRecord, state_dir: Optional[Path] = None) -> Path:
    target = _record_path(record.job_id, state_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{record.job_id}.{os.getpid()}.tmp"
    payload = json.dumps(asdict(record), sort_keys=True) + "\n"
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return target


def delete_record(job_id: str, state_dir: Optional[Path] = None) -> None:
    try:
        path = _record_path(job_id, state_dir)
        path.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        logger.warning("session_rotate_journal_delete_failed", job_id=job_id, error=str(exc))


def list_records(state_dir: Optional[Path] = None) -> List[InflightRecord]:
    folder = journal_dir(state_dir)
    if not folder.is_dir():
        return []
    records: List[InflightRecord] = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("session_rotate_journal_corrupt", path=str(path), error=str(exc))
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        rec = InflightRecord.from_dict(data) if isinstance(data, dict) else None
        if rec is None:
            logger.warning("session_rotate_journal_malformed", path=str(path))
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        records.append(rec)
    return records


def _default_ports(app_state: Any, target: str) -> Any:
    from src.core.session_rotate.live_ports import LivePorts  # noqa: PLC0415

    return LivePorts(app_state, target)


async def _recover_one(
    app_state: Any,
    record: InflightRecord,
    *,
    state_dir: Optional[Path],
    ports_factory: Callable[[Any, str], Any],
    max_retries: int,
    retry_sleep_s: float,
) -> str:
    target = record.tmux_name or record.session_id
    outcome = "removed"
    try:
        ports = ports_factory(app_state, target)
        facts = await ports.facts()
        notice = (
            f"rotation of {target} was interrupted by a server restart. "
            f"Handoff: {record.handoff_path}"
        )
        try:
            await ports.notify_owner(notice[:280])
        except Exception as exc:  # noqa: BLE001
            logger.warning("session_rotate_boot_notify_failed", job_id=record.job_id, error=str(exc))

        if facts is None or not facts.live:
            logger.info("session_rotate_boot_recovery_pane_not_live", job_id=record.job_id, target=target)
            outcome = "pane_not_live"
            return outcome

        prompt = handoff_mod.fallback_prompt(
            Path(record.handoff_path),
            record.old_conversation_id,
            Path(record.old_transcript) if record.old_transcript else None,
            record.marker,
            "server_restart",
        )
        for attempt in range(max(1, max_retries)):
            try:
                await ports.send(prompt, mode=SEND_POINTER)
                outcome = "fallback_sent"
                logger.info("session_rotate_boot_recovery_sent", job_id=record.job_id, target=target)
                return outcome
            except SendRefused as refusal:
                if not refusal.nothing_landed or attempt + 1 >= max_retries:
                    logger.warning(
                        "session_rotate_boot_recovery_send_refused",
                        job_id=record.job_id,
                        target=target,
                        code=refusal.code,
                    )
                    outcome = f"send_refused:{refusal.code}"
                    return outcome
            except Exception as exc:  # noqa: BLE001
                logger.warning("session_rotate_boot_recovery_error", job_id=record.job_id, target=target, error=str(exc))
                outcome = "error"
                return outcome
            await asyncio.sleep(retry_sleep_s)
    finally:
        await asyncio.to_thread(delete_record, record.job_id, state_dir)
    return outcome


async def recover_inflight_at_boot(
    app_state: Any,
    state_dir: Optional[Path] = None,
    *,
    ports_factory: Optional[Callable[[Any, str], Any]] = None,
    max_retries: int = 3,
    retry_sleep_s: float = 1.0,
) -> List[str]:
    records = await asyncio.to_thread(list_records, state_dir)
    if not records:
        return []
    manager = getattr(app_state, "session_manager", None)
    readopt_task = getattr(manager, "_boot_readopt_task", None) if manager is not None else None
    if readopt_task is not None and not readopt_task.done():
        try:
            await asyncio.wait_for(asyncio.shield(readopt_task), timeout=15.0)
        except (asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001
            logger.warning("session_rotate_boot_readopt_wait_ended", error=str(exc))
    factory = ports_factory or _default_ports
    outcomes: List[str] = []
    for record in records:
        outcome = await _recover_one(
            app_state,
            record,
            state_dir=state_dir,
            ports_factory=factory,
            max_retries=max_retries,
            retry_sleep_s=retry_sleep_s,
        )
        outcomes.append(f"{record.job_id}:{outcome}")
    return outcomes


def schedule_boot_recovery(app_state: Any, state_dir: Optional[Path] = None) -> Optional["asyncio.Task[List[str]]"]:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    task = loop.create_task(recover_inflight_at_boot(app_state, state_dir), name="rotate-inflight-recovery")
    _boot_tasks.add(task)
    task.add_done_callback(_boot_tasks.discard)
    return task
