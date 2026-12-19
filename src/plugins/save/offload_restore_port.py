
from __future__ import annotations


import structlog
from fastapi import HTTPException

from src.plugins.save.offload import constants as C, restore_chain, restore_routes
from src.plugins.sdk.offload_restore import OffloadRestoreResult

logger = structlog.get_logger()

_BACK = frozenset({restore_chain.STATUS_WRITTEN, restore_chain.STATUS_ALREADY_PRESENT, restore_chain.STATUS_DISK_NEWER})
STATUS_UNAVAILABLE = "unavailable"


def _http_reason(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, dict):
        return f"{detail.get('code', 'refused')}: {detail.get('detail', '')}".strip()
    return str(detail)


def _run(conversation_id: str) -> restore_routes.RestoreOut:
    return restore_routes.run_restore(None, conversation_id, False, C.AUTO_RESTORE_LOCK_WAIT_SECONDS)


class OffloadRestore:

    def restore_conversation(self, conversation_id: str) -> OffloadRestoreResult:
        try:
            out = _run(conversation_id)
        except HTTPException as exc:
            reason = _http_reason(exc)
            logger.warning("offload_auto_restore_unavailable", conversation_id=conversation_id, reason=reason)
            return OffloadRestoreResult(False, STATUS_UNAVAILABLE, reason)
        done = out.conversations[0] if out.conversations else None
        if done is None:
            return OffloadRestoreResult(False, restore_chain.STATUS_NO_POINT, "the vault has no restore point for this conversation")
        if done.status in _BACK:
            logger.info("offload_auto_restore", conversation_id=conversation_id, status=done.status, written=done.written)
            held_newer = "newer held copy" in (done.detail or "")
            return OffloadRestoreResult(True, done.status, done.detail if held_newer else "")
        reason = done.detail or (f"a different file is already at {', '.join(done.conflicts)}" if done.conflicts else "") or done.status
        logger.warning("offload_auto_restore_refused", conversation_id=conversation_id, status=done.status, reason=reason)
        return OffloadRestoreResult(False, done.status, reason)
