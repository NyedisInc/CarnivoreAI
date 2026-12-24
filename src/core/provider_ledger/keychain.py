
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Literal, Optional, Tuple

import structlog

logger = structlog.get_logger()

TIMEOUT_SECONDS = 5.0

_last_failure: Dict[Tuple[str, Optional[str]], int] = {}

ITEM_NOT_FOUND = 44


@dataclass(frozen=True)
class ItemRead:

    state: Literal["found", "absent", "unreadable"]
    password: Optional[str] = field(default=None, repr=False)


def read_password(
    service: str,
    *,
    account: Optional[str] = None,
    timeout: float = TIMEOUT_SECONDS,
) -> Optional[str]:
    return read_item(service, account=account, timeout=timeout).password


def read_item(service: str, *, account: Optional[str] = None, timeout: float = TIMEOUT_SECONDS) -> ItemRead:
    argv: List[str] = ["security", "find-generic-password", "-s", service]
    if account is not None:
        argv += ["-a", account]
    argv.append("-w")

    try:
        completed = subprocess.run(
            argv,
            executable=shutil.which("security"),
            close_fds=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("keychain_read_timeout", service=service, timeout=timeout)
        return ItemRead("unreadable")
    except OSError as exc:
        key = (service, account)
        level = logger.debug if _last_failure.get(key) == -1 else logger.warning
        _last_failure[key] = -1
        level(
            "keychain_read_unavailable", service=service, error=type(exc).__name__
        )
        return ItemRead("unreadable")

    if completed.returncode != 0:
        key = (service, account)
        level = logger.debug if _last_failure.get(key) == completed.returncode else logger.info
        _last_failure[key] = completed.returncode
        level("keychain_read_failed", service=service, status=completed.returncode)
        return ItemRead("absent" if completed.returncode == ITEM_NOT_FOUND else "unreadable")

    _last_failure.pop((service, account), None)

    password = (completed.stdout or "").strip()
    return ItemRead("found", password or None)
