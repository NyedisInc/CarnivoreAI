
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from src.core.provider_setup.attempts import (
    INSTALL_SETTLE_SECONDS,
    SIGN_IN_LATE_SECONDS,
    SIGN_IN_SETTLE_SECONDS,
    SIGN_IN_TIMEOUT_SECONDS,
    AddRefusal,
)
from src.core.provider_setup.installers import Tri
from src.models.provider_setup import NextStep, SetupReason

Login = Literal["yes", "no", "unmeasured", "failed", "expired"]


LiveLogin = Literal["found", "none", "unreadable"]


@dataclass(frozen=True)
class HelperTerminal:

    age: float = 0.0
    ended_for: float = 0.0


@dataclass(frozen=True)
class Facts:

    provider: str
    installed: Tri = "yes"
    install: Optional[HelperTerminal] = None
    sign_in: Optional[HelperTerminal] = None
    accounts_readable: bool = True
    has_account: bool = False
    login: Login = "unmeasured"
    same_login_as: Optional[str] = None
    same_folder_as: Optional[str] = None
    landed: bool = False
    different_identity: bool = False
    replacing: bool = False
    unlisted_login: bool = False
    agy_login: Literal["none", "listed", "unlisted"] = "none"
    login_is_fresh: bool = False
    arrived: bool = False
    login_saved: bool = False
    save_failed: bool = False
    save_unsure: bool = False
    missed_twice: bool = False
    own_terminal: bool = False
    newly_added: bool = False
    add_refusal: Optional[AddRefusal] = None
    owner_statusline: bool = False
    processes_unreadable: bool = False
    live_login: LiveLogin = "found"
    moved_twice: bool = False
    unheld: bool = False


@dataclass(frozen=True)
class Decision:

    signed_in: Tri
    added: Tri
    next: NextStep
    reason: SetupReason


def decide(facts: Facts) -> Decision:
    if facts.installed == "unknown":
        return Decision("unknown", "unknown", "check_again", "install_check_failed")
    if facts.installed == "no":
        return _install(facts)
    if not facts.accounts_readable:
        return Decision("unknown", "unknown", "check_again", "accounts_unreadable")
    return _antigravity(facts) if facts.provider == "antigravity" else _managed(facts)


def _install(facts: Facts) -> Decision:
    if facts.install is None:
        return Decision("unknown", "unknown", "install", "not_installed")
    if facts.install.ended_for >= INSTALL_SETTLE_SECONDS:
        return Decision("unknown", "unknown", "install", "install_ended")
    return Decision("unknown", "unknown", "wait_install", "install_running")


def sign_in_is_over(terminal: HelperTerminal) -> bool:
    return terminal.ended_for >= SIGN_IN_SETTLE_SECONDS or terminal.age >= SIGN_IN_TIMEOUT_SECONDS


def _sign_in_ended(terminal: HelperTerminal, signed_in: Tri, added: Tri) -> Optional[Decision]:
    if terminal.ended_for >= SIGN_IN_SETTLE_SECONDS:
        return Decision(signed_in, added, "sign_in", "sign_in_closed")
    if terminal.age >= SIGN_IN_TIMEOUT_SECONDS:
        return Decision(signed_in, added, "sign_in", "sign_in_timed_out")
    return None


def _not_told(facts: Facts) -> Decision:
    return Decision("unknown", "no", "check_again", "sign_in_expired" if facts.login == "expired" else "sign_in_check_failed")


def _managed(facts: Facts) -> Decision:
    if not facts.has_account:
        if facts.unlisted_login:
            return Decision("yes", "no", "add", _refused(facts) or "ready_to_add")
        return Decision("no", "no", "sign_in", "sign_in_needed")
    if facts.login == "yes" and facts.replacing and facts.sign_in is not None and _sign_in_ended(facts.sign_in, "yes", "yes") is None:
        return Decision("yes", "yes", "wait_sign_in", "checking" if facts.sign_in.ended_for > 0 else "sign_in_running")
    if facts.login == "yes":
        if facts.same_folder_as:
            return Decision("yes", "yes", "done", "same_folder")
        if facts.same_login_as:
            return Decision("yes", "yes", "done", "same_login")
        return Decision("yes", "yes", "done", "different_account" if facts.different_identity else "added")
    signed_in: Tri = "no" if facts.login == "no" else "unknown"
    if facts.landed and facts.sign_in is not None and facts.sign_in.ended_for > 0:
        if facts.sign_in.ended_for < SIGN_IN_LATE_SECONDS:
            return Decision("unknown", "no", "wait_sign_in", "checking")
        if facts.login != "no":
            return Decision("unknown", "no", "check_again", "sign_in_check_failed")
    if facts.sign_in is not None and not (facts.login == "unmeasured" and facts.sign_in.ended_for >= SIGN_IN_SETTLE_SECONDS):
        ended = _sign_in_ended(facts.sign_in, signed_in, "no")
        if ended is None:
            settling = facts.sign_in.ended_for > 0
            return Decision(signed_in, "no", "wait_sign_in", "checking" if settling else "sign_in_running")
        if facts.login in ("failed", "expired"):
            return _not_told(facts)
        return ended
    if facts.login in ("failed", "expired"):
        return _not_told(facts)
    if facts.login == "unmeasured":
        return Decision("unknown", "no", "wait_check", "checking")
    return Decision("no", "no", "sign_in", "sign_in_needed")


def _antigravity(facts: Facts) -> Decision:
    if facts.newly_added:
        return Decision("yes", "yes", "done", "added")
    if facts.owner_statusline:
        return Decision("unknown", "no", "check_again", "owner_statusline")
    if facts.processes_unreadable:
        return Decision("unknown", "unknown", "wait_check", "processes_unreadable")
    if facts.live_login == "unreadable":
        return Decision("unknown", "unknown", "check_again", "live_unreadable")
    ended = _sign_in_ended(facts.sign_in, "unknown", "no") if facts.sign_in is not None else None
    waiting = facts.sign_in is not None and ended is None
    offered = facts.agy_login == "unlisted" and (facts.own_terminal or waiting)
    look_again: NextStep = "wait_sign_in" if waiting else "sign_in"
    if offered and facts.live_login == "none":
        return Decision("unknown", "no", look_again, "no_live_login")
    if offered and facts.add_refusal == "moved":
        return Decision("yes", "no", "add", "login_moved_again") if facts.moved_twice else Decision("yes", "no", "sign_in", "login_moved")
    if offered and not facts.arrived and facts.unheld:
        return Decision("yes", "no", look_again, "login_unheld")
    if waiting:
        return _agy_waiting(facts)
    seen: Tri = "yes" if facts.agy_login != "none" and facts.login_is_fresh else "unknown"
    if offered:
        return Decision("yes", "no", "add", _refused(facts) or "ready_to_add")
    if facts.agy_login == "unlisted":
        return Decision(seen, "no", "sign_in", "login_seen")
    if ended is not None:
        return ended
    return Decision(seen, "no", "sign_in", "already_added" if facts.agy_login == "listed" else "sign_in_needed")


def _agy_waiting(facts: Facts) -> Decision:
    if facts.agy_login == "unlisted":
        refused = _refused(facts)
        if refused or facts.arrived:
            return Decision("yes", "no", "add", refused or "signed_in_here")
        return Decision("yes", "no", "wait_sign_in", "unlisted_waiting")
    if facts.agy_login == "listed":
        if facts.login_saved:
            return Decision("yes", "no", "wait_sign_in", "switch_unsaved" if facts.save_failed else "already_added")
        if facts.save_unsure:
            return Decision("yes", "no", "wait_sign_in", "save_unsure_again" if facts.missed_twice else "save_unsure")
        if facts.save_failed:
            return Decision("yes", "no", "wait_sign_in", "save_failed")
        return Decision("yes", "no", "wait_sign_in", "save_login")
    settling = facts.sign_in is not None and facts.sign_in.ended_for > 0
    return Decision("unknown", "no", "wait_sign_in", "checking" if settling else "sign_in_running")


def _refused(facts: Facts) -> Optional[SetupReason]:
    if facts.add_refusal in (None, "moved"):
        return None
    return "login_changed" if facts.add_refusal == "changed" else "add_failed"
