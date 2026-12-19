
from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Literal, Optional, Set

import structlog

from src.core.safe_file_write import SafeFileWriteError, UnsafeFileTargetError, write_private_file

logger = structlog.get_logger(__name__)

SIGN_IN_TIMEOUT_SECONDS = 30 * 60.0
INSTALL_SETTLE_SECONDS = 5.0
SIGN_IN_SETTLE_SECONDS = 25.0
SIGN_IN_LATE_SECONDS = 180.0
BOOK_FILE = "provider-setup.json"

AddRefusal = Literal["failed", "changed", "moved"]


@dataclass
class Attempt:

    session_id: str
    started_at: float
    account_id: Optional[str] = None
    expected_identity: Optional[str] = None
    known_ids: FrozenSet[str] = frozenset()
    replaces: Optional[str] = None
    ended_since: Optional[float] = None
    tmux: Optional[str] = None
    epoch: Optional[int] = None
    held_login: bool = False
    found_id: Optional[str] = None
    saved_id: Optional[str] = None
    unsaved_id: Optional[str] = None
    unsure_id: Optional[str] = None
    misses: int = 0
    moved_id: Optional[str] = None
    moves: int = 0
    shown: bool = False
    had_login: bool = False
    rearm: bool = False

    def count_move(self, account_id: str) -> None:
        self.moves = self.moves + 1 if self.moved_id == account_id else 1
        self.moved_id = account_id

    def note(self, ended: bool, now: float) -> float:
        if not ended:
            self.ended_since = None
            return 0.0
        if self.ended_since is None:
            self.ended_since = now
        return now - self.ended_since


@dataclass
class ProviderAttempts:

    install: Optional[Attempt] = None
    sign_in: Optional[Attempt] = None
    add_refusal: Optional[AddRefusal] = None
    added_id: Optional[str] = None
    restored: bool = False
    created: Set[str] = field(default_factory=set)
    held: Optional[str] = field(default=None, repr=False)
    held_for: Optional[str] = None
    seen: Optional[str] = field(default=None, repr=False)
    seen_for: Optional[str] = None
    seen_alone: bool = False
    hold_number: int = 0
    live_refused: bool = False

    def hold(self, login: Optional[str], seconds: float = SIGN_IN_TIMEOUT_SECONDS) -> None:
        self.drop_held()
        self.held, number = login, self.hold_number
        asyncio.get_running_loop().call_later(seconds, self._expire, number)

    def see(self, account_id: str, login: Optional[str], *, again: bool = False, alone: bool = False) -> None:
        first = self.seen_for != account_id
        if login is not None and (again or (first and login != self.held)):
            self.seen, self.seen_for, self.seen_alone = login, account_id, alone
        elif not first and not alone:
            self.seen_alone = False
        elif login is not None and not first and self.seen_alone:
            self.seen = login

    def still_seen(self, account_id: str, live: str) -> bool:
        return self.seen_for == account_id and self.seen == live

    def still_holds(self, live: str) -> bool:
        return self.held is not None and self.held == live

    def _expire(self, number: int) -> None:
        if number == self.hold_number:
            self.drop_held()

    def drop_held(self) -> None:
        self.held, self.held_for, self.hold_number = None, None, self.hold_number + 1
        self.seen, self.seen_for = None, None


def _attempt_from(raw: Any) -> Optional[Attempt]:
    if not isinstance(raw, dict):
        return None
    try:
        return Attempt(**{**raw, "known_ids": frozenset(raw.get("known_ids") or ()), "ended_since": None, "rearm": True})
    except TypeError:
        return None


@dataclass
class AttemptBook:

    rows: Dict[str, ProviderAttempts] = field(default_factory=dict)
    folder: Optional[Path] = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def of(self, provider: str) -> ProviderAttempts:
        return self.rows.setdefault(provider, ProviderAttempts())

    def clear(self, provider: str) -> None:
        row = self.rows.pop(provider, None)
        if row is not None:
            row.drop_held()

    def load(self, folder: Path) -> None:
        with self.lock:
            if self.folder != folder:
                self.rows = self._read(folder)
                self.folder = folder

    @staticmethod
    def _read(folder: Path) -> Dict[str, ProviderAttempts]:
        rows: Dict[str, ProviderAttempts] = {}
        try:
            kept = json.loads((folder / BOOK_FILE).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return rows
        except (OSError, ValueError) as exc:
            logger.warning("provider_setup_attempts_unreadable", error=type(exc).__name__)
            return rows
        for provider, row in (kept.items() if isinstance(kept, dict) else ()):
            if isinstance(row, dict):
                install, sign_in = _attempt_from(row.get("install")), _attempt_from(row.get("sign_in"))
                created = {str(i) for i in row.get("created") or ()}
                if install or sign_in or created:
                    rows[provider] = ProviderAttempts(install, sign_in, restored=True, created=created)
        return rows

    def note_created(self, folder: Path, provider: str, account_id: str) -> None:
        self.load(folder)
        self.of(provider).created.add(account_id)
        self.save()

    def save(self) -> None:
        if self.folder is None:
            return
        kept = {
            name: {
                "created": sorted(row.created),
                **{step: {**asdict(a), "known_ids": sorted(a.known_ids)} for step, a in (("install", row.install), ("sign_in", row.sign_in)) if a},
            }
            for name, row in self.rows.items() if row.install or row.sign_in or row.created
        }
        try:
            write_private_file(self.folder, BOOK_FILE, json.dumps(kept).encode("utf-8"), 0o600)
        except (OSError, SafeFileWriteError, UnsafeFileTargetError) as exc:
            logger.warning("provider_setup_attempts_not_kept", error=type(exc).__name__)


BOOK = AttemptBook()


def new_attempt(manager: Any, session_id: str, **known: Any) -> Attempt:
    session = manager._registry.sessions.get(session_id)
    return Attempt(
        session_id=session_id, started_at=time.time(), tmux=getattr(session, "tmux_session", None),
        epoch=getattr(session, "tmux_created_epoch", None), **known,
    )
