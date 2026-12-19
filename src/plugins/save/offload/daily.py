
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Tuple

import structlog
from fastapi import HTTPException

from src.plugins.save.engine import layout
from src.plugins.save.offload import constants as C
from src.plugins.save.offload import settings

if TYPE_CHECKING:
    from src.plugins.save.offload.batch_routes import BatchOut

logger = structlog.get_logger()

MEMORY_FILE = "vault-offload-agent-daily.json"
IDLE_MEMORY_FILE = "vault-offload-idle-daily.json"


@dataclass(frozen=True)
class Kind:

    name: str
    memory_file: str
    switch_on: Callable[[Path], bool]
    start: Callable[[], Optional[BatchOut]]


def _start_agent() -> Optional[BatchOut]:
    from src.plugins.save.offload import batch_routes  # noqa: PLC0415

    return batch_routes.start_agent_daily()


def _start_idle() -> Optional[BatchOut]:
    from src.plugins.save.offload import batch_routes  # noqa: PLC0415

    return batch_routes.start_idle_daily()


AGENT = Kind("agent", MEMORY_FILE, settings.agent_daily_enabled, _start_agent)
IDLE = Kind("idle", IDLE_MEMORY_FILE, settings.idle_daily_enabled, _start_idle)
KINDS: Tuple[Kind, ...] = (AGENT, IDLE)

_JOB_LOCK = threading.Lock()
_JOB: Optional[threading.Thread] = None


def _read(root: Path, kind: Kind = AGENT) -> Dict[str, Any]:
    try:
        data = json.loads((Path(root) / kind.memory_file).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("offload_daily_memory_unreadable", kind=kind.name, error=str(exc)[:200])
        return {}
    return data if isinstance(data, dict) else {}


def _write(root: Path, data: Dict[str, Any], kind: Kind = AGENT) -> None:
    try:
        layout.atomic_write_json(Path(root) / kind.memory_file, data)
    except OSError as exc:
        logger.error("offload_daily_memory_unwritable", kind=kind.name, error=str(exc)[:200])


def due(root: Path, now: float, kind: Kind = AGENT) -> bool:
    memory = _read(root, kind)
    done, attempt = memory.get("last_done_at"), memory.get("last_attempt_at")
    if isinstance(done, (int, float)) and now - done < C.AGENT_DAILY_SECONDS:
        return False
    return not (isinstance(attempt, (int, float)) and now - attempt < C.AGENT_DAILY_RETRY_SECONDS)


def _summary(runner: Any, batch_id: str) -> Dict[str, Any]:
    found = runner.get(batch_id)
    if found is None:
        return {}
    return {"state": found.state, "planned": found.planned, "offloaded": found.count(C.ITEM_OFFLOADED), "skipped": found.count(C.ITEM_SKIPPED),
            "failed": found.count(C.ITEM_FAILED), "bytes": found.bytes}


def _run_kind(root: Path, now: float, kind: Kind) -> None:
    from src.plugins.save.offload import batch_routes  # noqa: PLC0415

    memory = {**_read(root, kind), "last_attempt_at": now}
    try:
        started = kind.start()
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": str(exc.status_code)}
        logger.info("offload_daily_not_started", kind=kind.name, code=detail.get("code"), detail=str(detail.get("detail", ""))[:200])
        _write(root, {**memory, "last_result": {"started": False, "code": detail.get("code")}}, kind)
        return
    except Exception as exc:  # noqa: BLE001
        logger.error("offload_daily_crashed", kind=kind.name, error_type=type(exc).__name__, error=str(exc)[:300])
        _write(root, {**memory, "last_result": {"started": False, "code": "crashed"}}, kind)
        return
    memory["last_done_at"] = now
    if started is None:
        logger.info("offload_daily_nothing_to_offload", kind=kind.name)
        _write(root, {**memory, "last_result": {"started": False, "code": "nothing_to_offload"}}, kind)
        return
    _write(root, {**memory, "last_result": {"started": True, "batch": started.id, "planned": started.planned}}, kind)
    if not batch_routes.RUNNER.join(timeout=C.AGENT_DAILY_JOIN_SECONDS):
        logger.warning("offload_daily_still_running", kind=kind.name, batch=started.id, waited_seconds=C.AGENT_DAILY_JOIN_SECONDS)
    result = _summary(batch_routes.RUNNER, started.id)
    logger.info("offload_daily_ended", kind=kind.name, batch=started.id, **result)
    _write(root, {**memory, "last_result": {"started": True, "batch": started.id, **result}}, kind)


def _job(root: Path, now: float, kinds: Tuple[Kind, ...] = (AGENT,)) -> None:
    began = time.time()
    for kind in kinds:
        _run_kind(root, now + (time.time() - began), kind)


def tick(root: Path, state_dir: Path, now: float) -> bool:
    global _JOB  # noqa: PLW0603
    try:
        due_kinds = tuple(k for k in KINDS if settings.is_enabled(state_dir) and k.switch_on(state_dir) and due(root, now, k))
    except (OSError, ValueError) as exc:
        logger.error("offload_daily_check_failed", error_type=type(exc).__name__, error=str(exc)[:200])
        return False
    if not due_kinds:
        return False
    with _JOB_LOCK:
        if _JOB is not None and _JOB.is_alive():
            return False
        _JOB = threading.Thread(target=_job, args=(root, now, due_kinds), name="save-offload-daily", daemon=True)
        _JOB.start()
    return True
