
from __future__ import annotations

import json
import time
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, get_args

import pytest

from src.core.agy import accounts as agy_accounts
from src.core.claude_resume_argv import ProcessRow
from src.core.provider_ledger import default_login, poller
from src.core.provider_setup import agy_login, gather as gather_module, installers, terminal_state
from src.core.provider_setup.attempts import SIGN_IN_TIMEOUT_SECONDS, Attempt, ProviderAttempts
from src.core.provider_setup.decide import decide, Facts, HelperTerminal, LiveLogin, Login
from src.core.provider_setup.installers import Tri
from src.core.sessions.sidecars import AttachmentSidecars
from src.models.provider_setup import NextStep, SetupReason

PROVIDERS = ("claude", "codex", "antigravity")
MANAGED = ("claude", "codex")


class World:

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str) -> None:
        self.provider, self.tmp, self.patch = provider, tmp_path, monkeypatch
        self.config = tmp_path / "config.json"
        monkeypatch.setenv("HOME", str(tmp_path))
        self.attempts = ProviderAttempts()
        self.manager = SimpleNamespace(_sidecars=AttachmentSidecars(), _registry=SimpleNamespace(sessions={}, backends={}))
        self.accounts([])
        self.cli("yes")
        self.ended(False)
        self.ledger({})
        self.agy(None)
        monkeypatch.setattr(default_login, "login_identity", lambda _path: None)
        monkeypatch.setattr(default_login, "codex_login_id", lambda _home: None)

    def accounts(self, ids: list[str], used: bool = True) -> None:
        managed = self.provider != "antigravity"
        rows = [{"id": i, "name": i.upper(), "provider": self.provider, "managed": managed, "claude_config_dir": str(self.tmp / "p" / i),
                 "codex_home": str(self.tmp / "p" / i)} for i in ids]
        for folder in (self.tmp / "p" / i for i in ids if used):
            folder.mkdir(parents=True, exist_ok=True)
            for name in (".claude.json", "auth.json"):
                (folder / name).write_text("{}", encoding="utf-8")
        self.config.write_text(json.dumps({"provider_accounts": {"accounts": rows}}), encoding="utf-8")

    def cli(self, answer: str) -> None:
        def find() -> Any:
            if answer == "unknown":
                raise PermissionError("no look")
            return "/x/cli" if answer == "yes" else None

        row = installers.INSTALLERS[self.provider]
        self.patch.setitem(installers.INSTALLERS, self.provider, installers.Installer(row.provider, row.label, row.page, row.command, find))

    def ended(self, ended: bool) -> None:
        self.patch.setattr(terminal_state, "has_ended", lambda *_a, **_k: ended)
        self.patch.setattr(terminal_state, "is_live", lambda _m, _sid: not ended)

    def ledger(self, states: Dict[str, str], identity: str = "new@example.com") -> None:
        rows = [SimpleNamespace(id=i, credential_state=s, identity=identity) for i, s in states.items()]
        self.patch.setattr(poller, "snapshot", lambda: SimpleNamespace(accounts=rows))

    def agy(self, email: Any, owner_statusline: bool = False, ago: float = 0.0, own: bool = True, readable: bool = True,
            live: str = "found") -> None:
        from src.core.agy import install as agy_install, ledger as agy_ledger

        login = agy_login.AgyLogin(email, agy_accounts.account_id_for_email(email), time.time() - ago) if email else None
        self.patch.setattr(agy_login, "shown_in", lambda *_a, **_k: login if own else None)
        self.patch.setattr(terminal_state, "list_process_table", lambda: [ProcessRow(1, 0, "/sbin/launchd")] if readable else None)
        self.patch.setattr(agy_ledger, "newest_state", lambda _sd: {"email": email, "written_at": time.time() - ago} if email else None)
        self.patch.setattr(agy_install, "owner_statusline", lambda: owner_statusline)

        def read_live() -> Any:
            if live == "unreadable":
                raise agy_accounts.AgyAccountError("live_unreadable")
            return "blob" if live == "found" else None

        self.patch.setattr(agy_accounts, "read_live", read_live)

    def started(self, step: str, *, ago: float = 10.0, ended_ago: float | None = None, **known: Any) -> None:
        now = time.time()
        attempt = Attempt("ses_1", now - ago, ended_since=None if ended_ago is None else now - ended_ago, **known)
        setattr(self.attempts, step, attempt)
        self.ended(ended_ago is not None)

    def answer(self, account_id: str | None = None) -> tuple[str, str, str, str, str]:
        reading = gather_module.gather(self.provider, account_id=account_id, manager=self.manager, attempts=self.attempts,
                                       config_path=self.config, state_dir=self.tmp)
        self.reading = reading
        found = decide(reading.facts)
        return reading.facts.installed, found.signed_in, found.added, found.next, found.reason


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    return lambda provider: World(tmp_path, monkeypatch, provider)



@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize(
    "cli, started, expected",
    [
        ("no", None, ("no", "unknown", "unknown", "install", "not_installed")),
        ("no", {}, ("no", "unknown", "unknown", "wait_install", "install_running")),
        ("no", {"ended_ago": 1.0}, ("no", "unknown", "unknown", "wait_install", "install_running")),
        ("no", {"ended_ago": 60.0}, ("no", "unknown", "unknown", "install", "install_ended")),
        ("unknown", None, ("unknown", "unknown", "unknown", "check_again", "install_check_failed")),
    ],
)
def test_install_states(world, provider: str, cli: str, started: Any, expected: tuple) -> None:
    w = world(provider)
    w.cli(cli)
    if started is not None:
        w.started("install", **started)
    assert w.answer() == expected


@pytest.mark.parametrize("provider", PROVIDERS)
def test_an_unreadable_account_list_is_never_an_empty_one(world, provider: str) -> None:
    w = world(provider)
    w.config.write_text("{ not json", encoding="utf-8")
    assert w.answer() == ("yes", "unknown", "unknown", "check_again", "accounts_unreadable")



@pytest.mark.parametrize("provider", MANAGED)
@pytest.mark.parametrize(
    "credential, started, expected",
    [
        ("ok", None, ("yes", "yes", "yes", "done", "added")),
        ("rate_limited", None, ("yes", "yes", "yes", "done", "added")),
        ("missing", None, ("yes", "no", "no", "sign_in", "sign_in_needed")),
        ("refused", None, ("yes", "no", "no", "sign_in", "sign_in_needed")),
        ("expired", None, ("yes", "unknown", "no", "check_again", "sign_in_expired")),
        ("unknown", None, ("yes", "unknown", "no", "wait_check", "checking")),
        (None, None, ("yes", "unknown", "no", "wait_check", "checking")),
        ("error", None, ("yes", "unknown", "no", "check_again", "sign_in_check_failed")),
        ("missing", {}, ("yes", "no", "no", "wait_sign_in", "sign_in_running")),
        ("missing", {"ended_ago": 5.0}, ("yes", "no", "no", "wait_sign_in", "checking")),
        ("missing", {"ended_ago": 60.0}, ("yes", "no", "no", "sign_in", "sign_in_closed")),
        ("missing", {"ago": SIGN_IN_TIMEOUT_SECONDS + 5}, ("yes", "no", "no", "sign_in", "sign_in_timed_out")),
        ("error", {"ended_ago": 60.0}, ("yes", "unknown", "no", "check_again", "sign_in_check_failed")),
        ("ok", {"expected_identity": "old@example.com"}, ("yes", "yes", "yes", "done", "different_account")),
        ("ok", {"expected_identity": "new@example.com"}, ("yes", "yes", "yes", "done", "added")),
    ],
)
def test_claude_and_codex_sign_in_states(world, provider: str, credential: Any, started: Any, expected: tuple) -> None:
    w = world(provider)
    w.accounts(["work"])
    w.ledger({"work": credential} if credential else {})
    if started is not None:
        w.started("sign_in", account_id="work", **started)
    assert w.answer("work") == expected


@pytest.mark.parametrize("provider", MANAGED)
def test_no_account_named_yet(world, provider: str) -> None:
    assert world(provider).answer() == ("yes", "no", "no", "sign_in", "sign_in_needed")


@pytest.mark.parametrize("provider", MANAGED)
def test_the_same_login_twice_names_the_other_account(world, provider: str) -> None:
    w = world(provider)
    w.accounts(["work", "home"])
    w.ledger({"work": "ok", "home": "ok"})
    w.patch.setattr(default_login, "login_identity", lambda path: ("u1", None) if "/p/" in str(path) else None)
    w.patch.setattr(default_login, "codex_login_id", lambda home: "w/u" if "/p/" in home else None)
    assert w.answer("home") == ("yes", "yes", "yes", "done", "same_login")
    assert w.reading.other_name == "WORK"


@pytest.mark.parametrize("failed, reason", [(None, "ready_to_add"), ("failed", "add_failed")])
def test_codex_signed_in_here_but_not_listed_is_offered(world, failed: Any, reason: str) -> None:
    w = world("codex")
    w.attempts.add_refusal = failed
    w.patch.setattr(default_login, "codex_login_id", lambda home: "w/u" if home == "~/.codex" else None)
    assert w.answer() == ("yes", "yes", "no", "add", reason)


def test_a_reopened_panel_finds_the_account_already_signing_in(world) -> None:
    w = world("claude")
    w.accounts(["work"])
    w.started("sign_in", account_id="work")
    assert w.answer() == ("yes", "unknown", "no", "wait_sign_in", "sign_in_running")
    assert (w.reading.account_id, w.reading.account_name, w.reading.session_id) == ("work", "WORK", "ses_1")



JO = "agy-jo-example-com"


@pytest.mark.parametrize(
    "email, listed, started, extra, expected",
    [
        (None, [], None, {}, ("yes", "unknown", "no", "sign_in", "sign_in_needed")),
        ("jo@example.com", [], None, {}, ("yes", "yes", "no", "sign_in", "login_seen")),
        ("jo@example.com", [], {"ago": SIGN_IN_TIMEOUT_SECONDS + 5}, {}, ("yes", "yes", "no", "add", "ready_to_add")),
        ("jo@example.com", [], {"found_id": JO}, {"refusal": "failed"}, ("yes", "yes", "no", "add", "add_failed")),
        ("jo@example.com", [], {"found_id": JO}, {"refusal": "changed"}, ("yes", "yes", "no", "add", "login_changed")),
        ("jo@example.com", [], None, {"ago": 86400.0}, ("yes", "unknown", "no", "sign_in", "login_seen")),
        ("jo@example.com", [JO], None, {"ago": 86400.0}, ("yes", "unknown", "no", "sign_in", "already_added")),
        ("jo@example.com", [], {}, {}, ("yes", "yes", "no", "add", "signed_in_here")),
        ("jo@example.com", [], {"found_id": JO}, {}, ("yes", "yes", "no", "wait_sign_in", "unlisted_waiting")),
        ("jo@example.com", [JO], None, {}, ("yes", "yes", "no", "sign_in", "already_added")),
        (None, [], None, {"owner_statusline": True}, ("yes", "unknown", "no", "check_again", "owner_statusline")),
        ("jo@example.com", [], None, {"owner_statusline": True, "ago": 86400.0}, ("yes", "unknown", "no", "check_again", "owner_statusline")),
        ("jo@example.com", [JO], None, {"owner_statusline": True}, ("yes", "unknown", "no", "check_again", "owner_statusline")),
        ("jo@example.com", [], None, {"readable": False}, ("yes", "unknown", "unknown", "wait_check", "processes_unreadable")),
        (None, [], {}, {"readable": False}, ("yes", "unknown", "unknown", "wait_check", "processes_unreadable")),
        (None, [], {"ago": SIGN_IN_TIMEOUT_SECONDS + 5}, {"readable": False}, ("yes", "unknown", "unknown", "wait_check", "processes_unreadable")),
        ("jo@example.com", [], {"found_id": JO}, {"refusal": "moved"}, ("yes", "yes", "no", "sign_in", "login_moved")),
        ("jo@example.com", [], {"found_id": JO, "moved_id": JO, "moves": 1}, {"refusal": "moved"}, ("yes", "yes", "no", "sign_in", "login_moved")),
        ("jo@example.com", [], {"found_id": JO, "moved_id": JO, "moves": 2}, {"refusal": "moved"}, ("yes", "yes", "no", "add", "login_moved_again")),
        ("jo@example.com", [], {"found_id": JO, "moved_id": "agy-other", "moves": 2}, {"refusal": "moved"}, ("yes", "yes", "no", "sign_in", "login_moved")),
        ("jo@example.com", [], {"found_id": JO}, {"held": None}, ("yes", "yes", "no", "wait_sign_in", "login_unheld")),
        ("jo@example.com", [], {"ago": SIGN_IN_TIMEOUT_SECONDS + 5}, {"held": None}, ("yes", "yes", "no", "sign_in", "login_unheld")),
        ("jo@example.com", [], {}, {"held": None}, ("yes", "yes", "no", "add", "signed_in_here")),
        ("jo@example.com", [], {"found_id": JO}, {"live": "none"}, ("yes", "unknown", "no", "wait_sign_in", "no_live_login")),
        ("jo@example.com", [], {}, {"live": "none"}, ("yes", "unknown", "no", "wait_sign_in", "no_live_login")),
        ("jo@example.com", [], {"ago": SIGN_IN_TIMEOUT_SECONDS + 5}, {"live": "none"}, ("yes", "unknown", "no", "sign_in", "no_live_login")),
        ("jo@example.com", [], {"found_id": JO}, {"live": "unreadable"}, ("yes", "unknown", "unknown", "check_again", "live_unreadable")),
        ("jo@example.com", [], {}, {"refusal": "moved"}, ("yes", "yes", "no", "add", "signed_in_here")),
        (None, [], {}, {}, ("yes", "unknown", "no", "wait_sign_in", "sign_in_running")),
        ("jo@example.com", [JO], {"known_ids": frozenset({JO})}, {}, ("yes", "yes", "no", "wait_sign_in", "save_login")),
        ("jo@example.com", [JO], {"known_ids": frozenset({JO}), "unsaved_id": JO}, {}, ("yes", "yes", "no", "wait_sign_in", "save_failed")),
        ("jo@example.com", [JO], {"known_ids": frozenset({JO}), "saved_id": JO}, {}, ("yes", "yes", "no", "wait_sign_in", "already_added")),
        ("jo@example.com", [JO], {}, {}, ("yes", "yes", "yes", "done", "added")),
        (None, [], {"ended_ago": 60.0}, {}, ("yes", "unknown", "no", "sign_in", "sign_in_closed")),
        (None, [], {"ago": SIGN_IN_TIMEOUT_SECONDS + 5}, {}, ("yes", "unknown", "no", "sign_in", "sign_in_timed_out")),
    ],
)
def test_antigravity_states(world, email: Any, listed: list[str], started: Any, extra: dict, expected: tuple) -> None:
    w = world("antigravity")
    w.accounts(listed)
    w.agy(email, owner_statusline=extra.get("owner_statusline", False), ago=extra.get("ago", 0.0), own=started is not None,
          readable=extra.get("readable", True), live=extra.get("live", "found"))
    w.attempts.held = extra.get("held", "blob")
    w.attempts.add_refusal = extra.get("refusal")
    if started is not None:
        w.started("sign_in", **started)
    assert w.answer() == expected


def test_every_code_is_reachable_and_unknown_never_reads_as_missing() -> None:
    ends = (None, HelperTerminal(), HelperTerminal(ended_for=60.0), HelperTerminal(ended_for=600.0), HelperTerminal(age=SIGN_IN_TIMEOUT_SECONDS + 1))

    def switches(*names: str) -> list[dict]:
        return [dict(zip(names, row)) for row in product((False, True), repeat=len(names))]

    managed = [
        dict(row, login=login, same_login_as=same, same_folder_as=folder)
        for row, login, same, folder in product(
            switches("accounts_readable", "has_account", "unlisted_login", "landed", "different_identity", "replacing"),
            get_args(Login), (None, "x"), (None, "x"))
    ]
    agy = [
        dict(row, agy_login=login, add_refusal=refusal, live_login=live, moved_twice=extra, unheld=extra)
        for row, login, refusal, live, extra in product(
            switches("login_is_fresh", "arrived", "login_saved", "save_failed", "save_unsure", "missed_twice", "own_terminal", "newly_added", "owner_statusline",
                     "processes_unreadable"),
            ("none", "listed", "unlisted"), (None, "failed", "changed", "moved"),
            get_args(LiveLogin), (False, True))
    ]
    reached = set()
    for provider, installed, end in product(PROVIDERS, get_args(Tri), ends):
        for row in agy if provider == "antigravity" else managed:
            facts = Facts(provider, installed=installed, install=end, sign_in=end, **row)
            found = decide(facts)
            reached.add((found.next, found.reason))
            assert installed != "unknown" or found.next == "check_again"
            assert found.next != "done" or found.added == "yes"
            assert found.added != "yes" or found.next == "done" or facts.replacing
            assert found.reason != "signed_in_here" or (facts.arrived and end), "added unasked only for a login that arrived here"
            assert found.next != "add" or provider != "antigravity" or facts.live_login == "found", "no login to copy, nothing to add"
    assert {step for step, _ in reached} == set(get_args(NextStep))
    assert {reason for _, reason in reached} == set(get_args(SetupReason))


@pytest.mark.parametrize("provider", MANAGED)
def test_use_a_different_account_waits_for_the_new_login(world, provider: str) -> None:
    w = world(provider)
    w.accounts(["work"])
    w.started("sign_in", account_id="work", replaces="old@example.com")
    w.ledger({"work": "ok"}, identity="old@example.com")
    assert w.answer("work")[2:] == ("yes", "wait_sign_in", "sign_in_running")
    w.ledger({"work": "ok"}, identity="new@example.com")
    assert w.answer("work")[3:] == ("done", "added")
    w.ledger({"work": "ok"}, identity="old@example.com")
    w.started("sign_in", ended_ago=60.0, account_id="work", replaces="old@example.com")
    assert w.answer("work")[3:] == ("done", "added"), "closed without a change: the account still works as it was"



@pytest.mark.parametrize("provider", MANAGED)
@pytest.mark.parametrize(
    "credential, ended_ago, expected",
    [
        ("missing", 60.0, ("wait_sign_in", "checking")),
        (None, 60.0, ("wait_sign_in", "checking")),
        (None, 600.0, ("check_again", "sign_in_check_failed")),
        ("missing", 600.0, ("sign_in", "sign_in_closed")),
    ],
)
def test_a_login_that_landed_late_is_waited_for(world, provider: str, credential: Any, ended_ago: float, expected: tuple) -> None:
    w = world(provider)
    w.accounts(["work"])
    w.ledger({"work": credential} if credential else {})
    w.patch.setattr(default_login, "login_identity", lambda _path: ("u1", None))
    w.patch.setattr(default_login, "codex_login_id", lambda _home: "w/u")
    w.started("sign_in", ago=900.0, ended_ago=ended_ago, account_id="work")
    assert w.answer("work")[3:] == expected


@pytest.mark.parametrize("provider", MANAGED)
@pytest.mark.parametrize("used, expected", [(True, ("wait_check", "checking")), (False, ("sign_in", "sign_in_needed"))])
def test_an_unread_login_is_checked_and_a_brand_new_profile_signs_in(world, provider: str, used: bool, expected: tuple) -> None:
    w = world(provider)
    w.accounts(["work"], used=used)
    assert w.answer("work")[3:] == expected


@pytest.mark.parametrize("provider", MANAGED)
def test_unread_and_closed_is_not_called_a_failed_sign_in(world, provider: str) -> None:
    w = world(provider)
    w.accounts(["work"])
    w.started("sign_in", ended_ago=60.0, account_id="work")
    assert w.answer("work")[3:] == ("wait_check", "checking")


def test_claude_rewriting_its_own_file_is_not_a_new_login(world) -> None:
    w = world("claude")
    w.accounts(["work"])
    w.ledger({"work": "missing"})
    w.patch.setattr(default_login, "login_identity", lambda _path: ("u1", None))
    w.started("sign_in", ended_ago=60.0, account_id="work", had_login=True)
    assert w.answer("work")[3:] == ("sign_in", "sign_in_closed")
