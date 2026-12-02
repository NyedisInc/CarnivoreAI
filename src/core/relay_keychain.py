
from __future__ import annotations

import os
import re
import subprocess  # noqa: F401
import sys
from typing import Optional, Tuple

import structlog

from src.core import secret_store
from src.core.test_write_guard import running_under_test

logger = structlog.get_logger()

SERVICE = "ai.carnivore.relay.legacy-publish-token"

ACCOUNT = "carnivore"

DEVICE_KEY_SERVICE = "ai.carnivore.relay.device-key"

FEDERATION_KEY_SERVICE = "ai.carnivore.federation.key"

CATALOG_GUEST_KEY_SERVICE = "ai.carnivore.catalog.guest-key"

BYOAI_KEY_SERVICE = "carnivore-byoai"

ARGENT_CLI_SERVICE = "carnivore-argent-cli"

NOTIFICATIONS_SERVICE = "carnivore-notifications"

MESSAGING_SERVICE = "carnivore-messaging"
NATIVE_PUSH_SERVICE = "carnivore-native-push"

TEST_SLOT_ENV = "CARNIVORE_SETTINGS_ENV_FILE"

_PRODUCTION_SERVICES = frozenset(
    {SERVICE, DEVICE_KEY_SERVICE, FEDERATION_KEY_SERVICE, BYOAI_KEY_SERVICE,
     NOTIFICATIONS_SERVICE, CATALOG_GUEST_KEY_SERVICE, NATIVE_PUSH_SERVICE, MESSAGING_SERVICE, ARGENT_CLI_SERVICE}
)

READ_OK = "ok"
READ_ABSENT = "absent"
READ_UNAVAILABLE = "unavailable"

_EXIT_NOT_FOUND = 44

SECURITY_BIN = "/usr/bin/security"

TIMEOUT_SECONDS = 5.0

_SAFE_SECRET = re.compile(r"[A-Za-z0-9_.~+/=:-]{1,4096}")


def is_safe_secret(value: str) -> bool:
    return bool(_SAFE_SECRET.fullmatch(value))


class KeychainWriteError(RuntimeError):
    pass


def _refused_under_test(service: str) -> bool:
    if service not in _PRODUCTION_SERVICES:
        return False
    return running_under_test() or bool(os.environ.get(TEST_SLOT_ENV))


_KEY_STORE_SERVICES = frozenset({DEVICE_KEY_SERVICE, FEDERATION_KEY_SERVICE})


def _key_store_for(service: str):
    if service not in _KEY_STORE_SERVICES or sys.platform == "darwin":
        return None
    if sys.platform == "win32":
        from src.core.key_store import dpapi_store
        return dpapi_store
    from src.core.key_store import file_store
    return file_store


def read_password_state(service: str, account: str) -> Tuple[str, Optional[str]]:
    if _refused_under_test(service):
        return READ_UNAVAILABLE, None
    store = _key_store_for(service)
    if store is not None:
        return store.read_state(service, account)
    backend = secret_store.backend_for()
    if backend is None:
        return READ_UNAVAILABLE, None
    return backend.read_state(service, account)


def read_password(service: str, account: str) -> Optional[str]:
    return read_password_state(service, account)[1]


def write_password(service: str, account: str, secret: str, replace: bool = True) -> None:
    if _refused_under_test(service):
        raise KeychainWriteError("the production item is refused under test")
    store = _key_store_for(service)
    if store is not None:
        store.write(service, account, secret, replace)
        return
    backend = secret_store.backend_for()
    if backend is None:
        raise KeychainWriteError("no secret store on this platform")
    backend.write(service, account, secret, replace)


def delete_password(service: str, account: str) -> bool:
    if _refused_under_test(service):
        return False
    store = _key_store_for(service)
    if store is not None:
        return store.delete(service, account)
    backend = secret_store.backend_for()
    return backend.delete(service, account) if backend is not None else False


def read_publish_token() -> Optional[str]:
    return read_password(SERVICE, ACCOUNT)


def store_publish_token(token: str) -> None:
    write_password(SERVICE, ACCOUNT, token)
