
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import structlog

from src.core import relay_keychain as rk

logger = structlog.get_logger()

SECRET_TOOL_BIN = "/usr/bin/secret-tool"
BUSCTL_BIN = "/usr/bin/busctl"

TIMEOUT_SECONDS = 5.0
STATUS_TIMEOUT_SECONDS = 3.0
_OK_CACHE_SECONDS = 30.0

_BUS = ("--user", "call", "org.freedesktop.secrets", "/org/freedesktop/secrets",
        "org.freedesktop.Secret.Service", "ReadAlias", "s", "default")

_MESSAGES = {
    "no_service": "no secret service is running: install and start gnome-keyring or kwallet",
    "no_default_collection": ("the secret service has no default keyring: log in to a desktop "
                              "session or create one with seahorse"),
    "locked": "the keyring is locked: unlock it by logging in to a desktop session",
}


@dataclass(frozen=True)
class StoreStatus:
    code: str
    message: str = ""

    @property
    def usable(self) -> bool:
        return self.code == "ok"


_cache: dict = {"until": 0.0}
_last_logged: dict = {"code": None}


def _busctl(args: tuple) -> Optional[str]:
    try:
        result = subprocess.run([BUSCTL_BIN, *args], capture_output=True, text=True,
                                timeout=STATUS_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def status() -> StoreStatus:
    if time.monotonic() < _cache["until"]:
        return StoreStatus("ok")
    reply = _busctl(_BUS)
    if reply is None:
        code = "no_service"
    else:
        parts = reply.split('"')
        path = parts[1] if len(parts) > 1 else "/"
        if path == "/":
            code = "no_default_collection"
        else:
            locked = _busctl(("--user", "get-property", "org.freedesktop.secrets", path,
                              "org.freedesktop.Secret.Collection", "Locked"))
            code = "locked" if locked is None or locked.endswith("true") else "ok"
    if code == "ok":
        _cache["until"] = time.monotonic() + _OK_CACHE_SECONDS
        _last_logged["code"] = None
        return StoreStatus("ok")
    if _last_logged["code"] != code:
        logger.warning("secret_service_unusable", status=code)
        _last_logged["code"] = code
    return StoreStatus(code, _MESSAGES[code])


def _attrs(service: str, account: str) -> list:
    return ["service", service, "account", account]


def read_state(service: str, account: str) -> Tuple[str, Optional[str]]:
    state = status()
    if not state.usable:
        logger.warning("relay_keychain_read_unusable", status=state.code)
        return rk.READ_UNAVAILABLE, None
    try:
        result = subprocess.run([SECRET_TOOL_BIN, "lookup", *_attrs(service, account)],
                                capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("relay_keychain_read_failed", error=type(exc).__name__)
        return rk.READ_UNAVAILABLE, None
    value = result.stdout.strip() if result.returncode == 0 else ""
    if value:
        return rk.READ_OK, value
    if result.returncode in (0, 1):
        return rk.READ_ABSENT, None
    logger.warning("relay_keychain_item_unread", exit_code=result.returncode)
    return rk.READ_UNAVAILABLE, None


def write(service: str, account: str, secret: str, replace: bool) -> None:
    for name, value in (("service", service), ("account", account), ("secret", secret)):
        if not rk._SAFE_SECRET.fullmatch(value):
            raise rk.KeychainWriteError(f"{name} has characters the secret store cannot take")
    state = status()
    if not state.usable:
        raise rk.KeychainWriteError(state.message)
    if not replace and read_state(service, account)[0] != rk.READ_ABSENT:
        raise rk.KeychainWriteError("the item already exists")
    try:
        result = subprocess.run(
            [SECRET_TOOL_BIN, "store", f"--label={service}:{account}", *_attrs(service, account)],
            input=secret, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        raise rk.KeychainWriteError(
            "the secret service did not answer in time: unlock the keyring or log in to a desktop session") from None
    except OSError as exc:
        raise rk.KeychainWriteError(
            f"secret-tool is not installed ({type(exc).__name__}): install libsecret-tools") from None
    if result.returncode != 0:
        raise rk.KeychainWriteError(f"secret-tool exited {result.returncode}")


def delete(service: str, account: str) -> bool:
    try:
        result = subprocess.run([SECRET_TOOL_BIN, "clear", *_attrs(service, account)],
                                capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0
