
from __future__ import annotations

import subprocess
from typing import Optional, Tuple

import structlog

from src.core import relay_keychain as rk

logger = structlog.get_logger()


def read_state(service: str, account: str) -> Tuple[str, Optional[str]]:
    try:
        result = subprocess.run(
            [rk.SECURITY_BIN, "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True, text=True, timeout=rk.TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("relay_keychain_read_failed", error=type(exc).__name__)
        return rk.READ_UNAVAILABLE, None
    if result.returncode != 0:
        absent = result.returncode == rk._EXIT_NOT_FOUND
        (logger.info if absent else logger.warning)(
            "relay_keychain_item_unread", exit_code=result.returncode)
        return (rk.READ_ABSENT if absent else rk.READ_UNAVAILABLE), None
    value = result.stdout.strip()
    return (rk.READ_OK, value) if value else (rk.READ_ABSENT, None)


def write(service: str, account: str, secret: str, replace: bool) -> None:
    for name, value in (("service", service), ("account", account), ("secret", secret)):
        if not rk._SAFE_SECRET.fullmatch(value):
            raise rk.KeychainWriteError(f"{name} has characters security -i cannot take")
    update = "-U " if replace else ""
    command = f"add-generic-password {update}-s {service} -a {account} -w {secret}\n"
    try:
        result = subprocess.run(
            [rk.SECURITY_BIN, "-i"], input=command, capture_output=True, text=True,
            timeout=rk.TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise rk.KeychainWriteError(type(exc).__name__) from None
    if result.returncode != 0 or result.stderr.strip():
        raise rk.KeychainWriteError(f"security exited {result.returncode}")


def delete(service: str, account: str) -> bool:
    try:
        result = subprocess.run(
            [rk.SECURITY_BIN, "delete-generic-password", "-s", service, "-a", account],
            capture_output=True, text=True, timeout=rk.TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0
