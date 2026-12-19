
from __future__ import annotations

import functools
import os
from typing import Dict, Optional

import structlog

from src.core.app_alerts import constants as AK
from src.core.app_alerts import service
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.check import HelperCheck

logger = structlog.get_logger(__name__)


def alert_key(check: HelperCheck) -> str:
    return K.ALERT_KEY_PREFIX + check.version_label


def short_version(check: HelperCheck) -> str:
    parts = check.version_label.split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 and all(p.isdigit() for p in parts[:2]) else check.version_label


def update_command(check: HelperCheck) -> str:
    return f"npm install -g {K.NPM_PACKAGE_NAME}@latest" if check.kind == K.KIND_NPM else "brew upgrade --cask codex"


def newer_codex(check: HelperCheck) -> Optional[str]:
    from src.core.codex_helpers import update  # noqa: PLC0415

    return update.cached_latest(check.binary, key=check.install_key)


def params_for(check: HelperCheck) -> Dict[str, str]:
    names = check.unapproved_names() or [K.HOST_NAME]
    params = {"version": short_version(check), "helpers": ", ".join(names), "agent": "codex",
              "folder": check.folder or os.path.dirname(check.binary),
              "update_command": update_command(check)}
    if check.repair is not None:
        params["step"] = check.repair.step or ""
        params["kept_at"] = check.repair.kept_at or check.repair.failed_copy_at or ""
    latest = newer_codex(check) if check.repair is not None and (check.repair.did_not_hold or check.repair.gave_up) else None
    if latest:
        params["latest"] = latest
    if check.verdict == K.OK and check.repair is not None:
        params["notify_variant"] = K.REPAIRED_NOTIFY_VARIANT
    elif check.verdict in K.NOTIFY_VARIANTS:
        params["notify_variant"] = K.NOTIFY_VARIANTS[check.verdict]
    return params


def detail_key_for(check: HelperCheck) -> str:
    fix = check.repair
    if check.verdict == K.HOST_FAILED and fix is not None and fix.outcome == K.REPAIR_FAILED:
        if check.kind == K.KIND_NPM:
            return K.NPM_FAILED_DETAIL_KEY
        return K.RESTORE_FAILED_DETAIL_KEY if fix.restored is False else K.REPAIR_FAILED_DETAIL_KEY
    if check.verdict == K.HOST_FAILED and fix is not None and fix.gave_up:
        return K.GAVE_UP_UPDATE_DETAIL_KEY if newer_codex(check) else K.GAVE_UP_DETAIL_KEY
    if check.verdict == K.HOST_FAILED and fix is not None and fix.did_not_hold:
        return K.DID_NOT_HOLD_UPDATE_DETAIL_KEY if newer_codex(check) else K.DID_NOT_HOLD_DETAIL_KEY
    return K.DETAIL_KEYS[check.verdict]


def repaired_detail_key(check: HelperCheck) -> str:
    again = check.repair is not None and check.repair.did_not_hold
    if check.kind == K.KIND_NPM:
        return K.NPM_REPAIRED_AGAIN_DETAIL_KEY if again else K.NPM_REPAIRED_DETAIL_KEY
    return K.REPAIRED_AGAIN_DETAIL_KEY if again else K.REPAIRED_DETAIL_KEY


def raise_repaired(check: HelperCheck) -> Optional[dict]:
    logger.info("codex_helpers_repaired", version=check.version_label, kept_at=check.repair.kept_at if check.repair else None)
    return service.raise_alert(K.REPAIRED_KEY_PREFIX + check.version_label, source=K.ALERT_SOURCE, severity=AK.SEV_INFO,
                               auto_resolve=False, title_key=K.REPAIRED_TITLE_KEY,
                               detail_key=repaired_detail_key(check), params=params_for(check))


def raise_npm_restore_failed(version: Optional[str], command: str) -> Optional[dict]:
    service.resolve_prefix(K.NPM_RESTORE_KEY_PREFIX, keep=K.NPM_RESTORE_KEY_PREFIX + "codex")
    return service.raise_alert(K.NPM_RESTORE_KEY_PREFIX + "codex", source=K.ALERT_SOURCE, severity=AK.SEV_ERROR, auto_resolve=True,
                               title_key=K.NPM_RESTORE_TITLE_KEY, detail_key=K.NPM_RESTORE_DETAIL_KEY,
                               params={"version": version or "", "command": command, "agent": "codex"})


def raise_npm_waiting(version: Optional[str]) -> Optional[dict]:
    return service.raise_alert(K.NPM_RESTORE_KEY_PREFIX + "waiting", source=K.ALERT_SOURCE, severity=AK.SEV_WARN, auto_resolve=True,
                               title_key=K.NPM_WAITING_TITLE_KEY, detail_key=K.NPM_WAITING_DETAIL_KEY,
                               params={"version": version or "", "agent": "codex"})


def raise_npm_stuck(pid: str) -> Optional[dict]:
    return service.raise_alert(K.NPM_RESTORE_KEY_PREFIX + "stuck", source=K.ALERT_SOURCE, severity=AK.SEV_ERROR, auto_resolve=True,
                               title_key=K.NPM_STUCK_TITLE_KEY, detail_key=K.NPM_STUCK_DETAIL_KEY,
                               params={"pid": pid, "agent": "codex"})


def approval_key(check: HelperCheck) -> str:
    return K.APPROVAL_KEY_PREFIX + check.version_label


def raise_approval(check: HelperCheck) -> Optional[dict]:
    logger.warning("codex_helpers_approval_pending", version=check.version_label, helpers=check.approval_pending)
    params = params_for(check)
    params["helpers"] = ", ".join(check.approval_pending)
    params["notify_variant"] = K.APPROVAL_NOTIFY_VARIANT
    return service.raise_alert(approval_key(check), source=K.ALERT_SOURCE, severity=AK.SEV_ERROR, auto_resolve=True,
                               title_key=K.APPROVAL_TITLE_KEY, detail_key=K.APPROVAL_DETAIL_KEY, params=params)


def resolve_approval(check: HelperCheck) -> int:
    return len(service.resolve(approval_key(check)))


def raise_for(check: HelperCheck) -> Optional[dict]:
    if not check.failing:
        return None
    logger.warning("codex_helpers_failing", version=check.version_label, verdict=check.verdict,
                   unapproved=check.unapproved_names(),
                   handshake=check.handshake.outcome if check.handshake else None)
    return service.raise_alert(alert_key(check), source=K.ALERT_SOURCE, severity=AK.SEV_ERROR, auto_resolve=True,
                               title_key=K.TITLE_KEYS[check.verdict], detail_key=detail_key_for(check),
                               params=params_for(check))


def resolve_for(check: HelperCheck) -> int:
    keep = None if check.verdict == K.OK else alert_key(check)
    return (len(service.resolve_prefix(K.ALERT_KEY_PREFIX, keep=keep))
            + len(service.resolve_prefix(K.APPROVAL_KEY_PREFIX, keep=approval_key(check))))


def resolve_npm_restore() -> int:
    return sum(len(service.resolve(K.NPM_RESTORE_KEY_PREFIX + form)) for form in ("codex", "waiting", "stuck"))


def npm_restore_open() -> bool:
    return service.is_open(K.NPM_RESTORE_KEY_PREFIX)


@functools.lru_cache(maxsize=1)
def _row_lines() -> Dict[str, str]:
    from src.core.notifications.catalog_lines import read_prefixed  # noqa: PLC0415

    return read_prefixed(("codex_helpers.row.",))


def row_text(check: HelperCheck) -> Optional[str]:
    if not check.failing:
        return None
    key = K.ROW_KEYS[check.verdict]
    try:
        template = _row_lines()[key]
    except (KeyError, OSError, ValueError) as exc:
        logger.error("codex_helpers_row_text_missing", key=key, error=str(exc))
        return key
    return template.format(**params_for(check))
