
from __future__ import annotations

import fcntl
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional

import structlog

from src.core.pack.relay import keychain_write
from src.core.provider_ledger import keychain

logger = structlog.get_logger()

LIVE_SERVICE = "gemini"
UNIFIED_ACCOUNT = "antigravity-unified"
OLD_ACCOUNT = "antigravity"
COPY_SERVICE = "Carnivore agy login"
PROVIDER = "antigravity"
LOCK_NAME = "agy-accounts.lock"


class AgyAccountError(Exception):

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def account_id_for_email(email: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (email or "").lower()).strip("-")[:48].strip("-")
    if not slug:
        raise AgyAccountError("bad_id")
    return "agy-" + slug


@dataclass(frozen=True)
class LiveItem:

    account: str
    exists: bool
    blob: Optional[str] = field(default=None, repr=False)


def live_item(*, only_one: bool = False) -> LiveItem:
    found: Optional[LiveItem] = None
    for account in (UNIFIED_ACCOUNT, OLD_ACCOUNT):
        read = keychain.read_item(LIVE_SERVICE, account=account)
        if read.state == "unreadable":
            raise AgyAccountError("live_unreadable")
        if read.state == "found":
            if found is not None:
                raise AgyAccountError("two_live_logins")
            found = LiveItem(account, True, read.password)
            if not only_one:
                break
    return found or LiveItem(UNIFIED_ACCOUNT, False)


def read_live() -> Optional[str]:
    return live_item().blob


def read_copy(account_id: str) -> Optional[str]:
    read = keychain.read_item(COPY_SERVICE, account=account_id)
    if read.state == "unreadable":
        raise AgyAccountError("copy_unreadable")
    return read.password


def has_copy(account_id: str) -> bool:
    return read_copy(account_id) is not None


def _write(service: str, account: str, blob: str) -> None:
    update = keychain.read_item(service, account=account).state == "found"
    try:
        keychain_write.write_item(service, blob, account=account, update=update, plain=True)
    except keychain_write.KeychainWriteError as exc:
        logger.warning("agy_account_write_failed", service=service, code=exc.code, length=len(blob))
        raise AgyAccountError("write_failed") from None


def write_live(item: LiveItem, blob: str) -> None:
    _write(LIVE_SERVICE, item.account, blob)


@contextmanager
def swap_lock(state_dir: Path) -> Iterator[None]:
    Path(state_dir).mkdir(parents=True, exist_ok=True)
    fd = os.open(str(Path(state_dir) / LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def snapshot(account_id: str, *, proof: Optional[Callable[[str], bool]] = None) -> None:
    blob = read_live()
    if blob is None:
        raise AgyAccountError("no_live_login")
    if proof is not None and not proof(blob):
        raise AgyAccountError("login_moved")
    save_copy(account_id, blob)


def save_copy(account_id: str, blob: str) -> None:
    _write(COPY_SERVICE, account_id, blob)
    logger.info("agy_account_snapshot", account_id=account_id)


def forget(account_id: str) -> bool:
    if not has_copy(account_id):
        return False
    try:
        keychain_write.delete_item(COPY_SERVICE, account=account_id)
    except keychain_write.KeychainWriteError as exc:
        logger.warning("agy_account_forget_failed", code=exc.code)
        raise AgyAccountError("write_failed") from None
    return True
