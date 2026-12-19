
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from src.models.provider_ledger import ProviderKind

SetupAnswer = Literal["yes", "no", "unknown"]

NextStep = Literal["install", "wait_install", "sign_in", "wait_sign_in", "wait_check", "add", "done", "check_again"]

SetupReason = Literal[
    "not_installed", "install_running", "install_ended", "install_check_failed", "accounts_unreadable",
    "sign_in_needed", "sign_in_running", "sign_in_closed", "sign_in_timed_out", "sign_in_check_failed", "sign_in_expired",
    "checking", "already_added", "same_login", "same_folder", "different_account", "owner_statusline", "ready_to_add", "login_seen",
    "signed_in_here", "unlisted_waiting", "save_login", "save_failed", "save_unsure", "save_unsure_again",
    "switch_unsaved", "login_changed", "login_moved", "login_moved_again", "login_unheld", "no_live_login", "live_unreadable", "processes_unreadable", "add_failed", "added",
]


class ProviderSetupState(BaseModel):
    """Where one provider stands in "install, sign in, added", and the one thing to do next."""

    provider: ProviderKind
    installed: SetupAnswer
    signed_in: SetupAnswer
    added: SetupAnswer
    next: NextStep
    reason: SetupReason
    install_command: str = Field(description="the command the server would run, for display only")
    install_page: str = Field(description="the vendor's own install page")
    session_id: Optional[str] = Field(None, description="the live terminal of the step being worked on")
    account_id: Optional[str] = None
    account_name: Optional[str] = None
    other_name: Optional[str] = Field(None, description="the account already on the list that this login belongs to")
    login_name: Optional[str] = Field(None, description="antigravity: the email of a login that was found and is not on the list")
    can_replace: bool = Field(False, description="whether a different login may be put in this account without signing another one out")


class ProviderSetupAccount(BaseModel):
    """Which configured claude or codex account a sign-in is for. Anything else in the body is refused."""

    model_config = ConfigDict(extra="forbid")

    account_id: Optional[str] = Field(None, max_length=200)
    replace: bool = Field(False, description="the person asked for a different login than the one that is, or may be, there now")


class ProviderSetupAdd(BaseModel):
    """How to add the login that was found. Anything else in the body is refused."""

    model_config = ConfigDict(extra="forbid")

    anyway: bool = Field(False, description="antigravity, after ``login_moved_again``: add the login the panel's own terminal names although it changed")


class ProviderSetupFinish(BaseModel):
    """What a canceled add leaves behind. ``created_account_id``: the row this panel itself added, removed only if the
    server saw it being created by this add and nobody signed in to it."""

    model_config = ConfigDict(extra="forbid")

    created_account_id: Optional[str] = Field(None, max_length=200)
