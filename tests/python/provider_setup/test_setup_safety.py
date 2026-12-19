
from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from src.api import provider_account_removal_routes, provider_ledger_routes, session_crud_routes
from src.core.account_switch import agy_rotate
from src.core.agy import accounts as agy_accounts, auto_capture, install as agy_install, ledger as agy_ledger, profile as agy_profile
from src.core.claude_resume_argv import ProcessRow
from src.core.provider_ledger import default_login, poller
from src.core.provider_setup import agy_start, terminal_state
from src.core.provider_setup.attempts import BOOK, BOOK_FILE
from src.core.sessions.sidecars import AttachmentSidecars

from .conftest import BASE, forget

A, B = "agy-a-example-com", "agy-b-example-com"
REAL_NEWEST = agy_ledger.newest_state
LIVE = ("gemini", "antigravity")


def copy_of(account_id: str) -> tuple:
    return (agy_accounts.COPY_SERVICE, account_id)


@pytest.fixture
def agy(bench):
    bench.present.add("antigravity")
    bench.patch.setattr(agy_ledger, "newest_state", REAL_NEWEST)
    bench.patch.setattr(agy_install, "owner_statusline", lambda: False)
    bench.patch.setattr(agy_install, "ensure_installed", lambda *_a, **_k: "current")
    bench.patch.setattr(agy_profile, "ensure_agy_profile", lambda *_a, **_k: False)
    bench.patch.setattr(agy_start, "prepare", lambda *_a: "agy-default")
    bench.patch.setattr(terminal_state, "list_process_table", lambda: [ProcessRow(4242, 1, "-zsh"), ProcessRow(5001, 4242, "/x/agy")])

    async def create(_request: Any, _body: Any) -> Any:
        return await bench.manager.create_session(session_id=f"ses_{len(bench.manager._registry.sessions)}", project_name="agy")

    bench.patch.setattr(session_crud_routes, "create_session", create)
    bench.keychain[LIVE] = "blob-a"

    def report(email: str, *, pid: int = 5001, ago: float = -1.0) -> None:
        folder = bench.state_dir / "agy-state"
        folder.mkdir(exist_ok=True)
        (folder / f"{pid}.json").write_text(json.dumps({"email": email, "written_at": time.time() - ago}))

    bench.report = report
    bench.post = lambda step, body=None: bench.client.post(f"{BASE}/antigravity/{step}", json=body or {}).json()
    bench.state = lambda: bench.client.get(f"{BASE}/antigravity").json()
    return bench


def listed(bench: Any, *ids: str, provider: str = "antigravity", **extra: Any) -> None:
    rows = [{"id": i, "name": i, "provider": provider, **extra} for i in ids]
    raw = json.loads(bench.config.read_text())
    raw["provider_accounts"] = {"accounts": rows}
    bench.config.write_text(json.dumps(raw))



def test_1_an_old_report_is_not_signed_in_now(agy) -> None:
    agy.report("a@example.com", ago=86400.0)
    state = agy.state()
    assert (state["signed_in"], state["next"], state["reason"], state.get("login_name")) == ("unknown", "sign_in", "login_seen", "a@example.com")


def test_1_only_a_login_that_arrived_in_this_panels_terminal_is_added_unasked(agy) -> None:
    agy.post("sign-in")
    agy.report("a@example.com")
    state = agy.state()
    assert (state["reason"], state.get("login_name")) == ("unlisted_waiting", "a@example.com"), "it was there all along: the person decides"
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) is None, "and the armed add leaves it alone too"
    agy.report("other@example.com", pid=7007, ago=-5.0)
    assert agy.state()["reason"] == "unlisted_waiting", "another session's login says nothing about this sign-in"
    agy.report("b@example.com", ago=-10.0)
    agy.keychain[LIVE] = "blob-b"
    assert agy.state()["reason"] == "signed_in_here"
    assert agy.post("add")["account_id"] == B and agy.keychain[copy_of(B)] == "blob-b"


def test_1_a_login_found_first_can_be_added_by_the_person(agy) -> None:
    agy.post("sign-in")
    agy.report("a@example.com")
    assert agy.post("add")["account_id"] == A



def _flip_before_the_write(bench: Any, email: str, pid: int = 7007) -> None:
    real = agy_accounts.swap_lock

    def lock(state_dir: Any) -> Any:
        bench.report(email, pid=pid, ago=-60.0)
        return real(state_dir)

    bench.patch.setattr(agy_accounts, "swap_lock", lock)


def test_2_a_login_that_changed_before_the_write_is_refused(agy) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "blob-a", LIVE: "blob-b"})
    agy.post("sign-in")
    agy.report("b@example.com")
    _flip_before_the_write(agy, "a@example.com", pid=5001)
    assert agy.post("add")["reason"] != "added"
    assert agy.keychain[copy_of(A)] == "blob-a", "A's saved login is untouched"
    assert copy_of(B) not in agy.keychain


def test_2_the_refusal_is_its_own_sentence_and_the_press_works_again(agy) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "blob-a", LIVE: "blob-a"})
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.state()
    agy.report("b@example.com", ago=-2.0)
    state = agy.post("add")
    assert (state["next"], state["reason"]) == ("add", "login_changed") and copy_of(B) not in agy.keychain
    agy.keychain[LIVE] = "blob-b"
    assert agy.post("add")["account_id"] == B and agy.keychain[copy_of(A)] == "blob-a"


def test_2_the_armed_add_is_held_to_the_same_account(agy) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "blob-a", LIVE: "blob-b"})
    auto_capture.arm()
    agy.report("b@example.com")
    _flip_before_the_write(agy, "a@example.com")
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) is None
    assert agy.keychain[copy_of(A)] == "blob-a"


def test_2_a_capture_for_a_new_account_refuses_one_that_is_listed(agy) -> None:
    listed(agy, A)
    agy.report("a@example.com")
    with pytest.raises(agy_rotate.CaptureError) as refusal:
        agy_rotate.capture_account(agy.config, state_dir=agy.state_dir, expected_id=A)
    assert refusal.value.code == "login_changed"



@pytest.fixture
def logins(bench) -> Any:
    bench.present.update({"claude", "codex"})
    opened: list[str] = []

    async def login(account_id: str, _request: Any) -> Any:
        opened.append(account_id)
        session = await bench.manager.create_session(session_id=f"ses_login{len(opened)}", project_name="login")
        return SimpleNamespace(session_id=session.id)

    bench.patch.setattr(provider_ledger_routes, "start_provider_account_login", login)
    bench.opened = opened

    def ledger(state: str) -> None:
        rows = [SimpleNamespace(id="work", credential_state=state, identity="w@example.com")]
        bench.patch.setattr(poller, "snapshot", lambda: SimpleNamespace(accounts=rows))

    bench.ledger = ledger
    return bench


def _profile(bench: Any, provider: str, **extra: Any) -> Callable[[], None]:
    folder = bench.home / "work"
    folder.mkdir()
    files = (folder / ".claude.json", folder / "auth.json")
    for file in files:
        file.write_text("{}")
    listed(bench, "work", provider=provider, claude_config_dir=str(folder), codex_home=str(folder), **extra)

    def sign_in() -> None:
        for file in files:
            file.write_text("{ }")
        bench.patch.setattr(default_login, "login_identity", lambda _p: ("u1", None))
        bench.patch.setattr(default_login, "codex_login_id", lambda home: "w/u" if str(bench.home) in home else None)

    return sign_in


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_3_a_login_the_ledger_notices_late_ends_as_added(logins, provider: str) -> None:
    sign_in = _profile(logins, provider)
    logins.ledger("missing")

    def press() -> dict:
        return logins.client.post(f"{BASE}/{provider}/sign-in", json={"account_id": "work"}).json()

    press()
    sign_in()
    logins.manager._registry.backends["ses_login1"].alive = False
    logins.client.get(f"{BASE}/{provider}?account_id=work")
    real = time.time
    logins.patch.setattr(time, "time", lambda: real() + 60.0)
    state = press()
    assert (state["next"], state["reason"], logins.opened) == ("wait_sign_in", "checking", ["work"]), "no second login is started"
    logins.ledger("ok")
    state = press()
    assert (state["next"], logins.opened) == ("done", ["work"]), "pressing again on a signed-in account opens nothing"


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_3_an_unread_login_is_only_checked_unless_the_person_asks(logins, provider: str) -> None:
    _profile(logins, provider)
    body = {"account_id": "work"}
    state = logins.client.post(f"{BASE}/{provider}/sign-in", json=body).json()
    assert (state["next"], logins.opened) == ("wait_check", [])
    assert state["can_replace"] is True
    asked = logins.client.post(f"{BASE}/{provider}/sign-in", json={**body, "replace": True}).json()
    assert (asked["next"], logins.opened) == ("wait_sign_in", ["work"])


@pytest.mark.parametrize("folder, names", [("~/.codex", ["work"]), ("~/.codex", ["work", "main"]), ("/p/shared", ["work", "main"])])
def test_4_a_login_another_one_shares_is_never_replaced(logins, folder: str, names: list) -> None:
    listed(logins, *names, provider="codex", codex_home=folder)
    logins.ledger("ok")
    logins.client.post(f"{BASE}/codex/sign-in", json={"account_id": "work"})
    body = logins.client.post(f"{BASE}/codex/sign-in", json={"account_id": "work", "replace": True}).json()
    assert logins.opened == []
    assert body["can_replace"] is False
    if len(names) > 1:
        assert (body["next"], body["reason"], body["other_name"]) == ("done", "same_folder", "main")



def test_5_the_current_login_is_saved_and_confirmed_before_the_switch(agy) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "older", LIVE: "blob-a"})
    agy.post("sign-in")
    agy.report("a@example.com")
    assert agy.state()["reason"] == "save_login", "nobody is told how to switch yet"
    state = agy.post("sign-in")
    assert agy.keychain[copy_of(A)] == "blob-a"
    assert (state["reason"], state["other_name"], len(agy.manager._registry.sessions)) == ("already_added", A, 1)


def _locked(*_a: Any, **_k: Any) -> None:
    raise agy_accounts.keychain_write.KeychainWriteError("locked")


def test_5_a_save_that_failed_is_said_and_going_on_is_the_persons_choice(agy) -> None:
    listed(agy, A)
    agy.post("sign-in")
    agy.report("a@example.com")
    real = agy_accounts.keychain_write.write_item
    agy.patch.setattr(agy_accounts.keychain_write, "write_item", _locked)
    assert agy.post("sign-in")["reason"] == "save_failed"
    agy.patch.setattr(agy_accounts.keychain_write, "write_item", real)
    assert agy.post("sign-in", {"replace": True})["reason"] == "switch_unsaved", "it does not claim a save"
    assert len(agy.manager._registry.sessions) == 1



def _restart(bench: Any, old: str, new: str | None) -> None:
    sessions, backends = bench.manager._registry.sessions, bench.manager._registry.backends
    row, backend = sessions.pop(old), backends.pop(old)
    if new:
        row.id = new
        sessions[new], backends[new] = row, backend
    bench.manager._sidecars = AttachmentSidecars()
    auto_capture.disarm()
    forget()


@pytest.mark.parametrize("provider", ["claude", "codex", "antigravity"])
def test_6_an_install_is_found_again_after_a_restart(bench, provider: str) -> None:
    first = bench.client.post(f"{BASE}/{provider}/install").json()["session_id"]
    _restart(bench, first, "adopted:carnivore_install")
    state = bench.client.post(f"{BASE}/{provider}/install").json()
    assert (state["session_id"], len(bench.manager._registry.sessions)) == ("adopted:carnivore_install", 1)


def test_6_the_antigravity_add_still_finishes_by_itself_after_a_restart(agy) -> None:
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.state()
    _restart(agy, "ses_0", "adopted:carnivore_agy")
    assert agy.state()["reason"] == "login_unheld", "which login was already there is remembered, but it is no longer held"
    assert auto_capture.armed()
    agy.report("b@example.com", ago=-2.0)
    agy.keychain[LIVE] = "blob-b"
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) == B


def test_6_a_terminal_that_did_not_come_back_is_said_with_a_button(bench) -> None:
    first = bench.client.post(f"{BASE}/claude/install").json()["session_id"]
    _restart(bench, first, None)
    bench.client.get(f"{BASE}/claude")
    real = time.time
    bench.patch.setattr(time, "time", lambda: real() + 60.0)
    state = bench.client.get(f"{BASE}/claude").json()
    assert (state["next"], state["reason"], state["session_id"]) == ("install", "install_ended", None)



def test_an_install_opens_where_no_project_is_made_of_it(bench) -> None:
    from src.core.session_project_binding import unmintable_reason

    sid = bench.client.post(f"{BASE}/claude/install").json()["session_id"]
    folder = bench.manager._registry.sessions[sid].asked["working_dir"]
    assert unmintable_reason(folder) is not None


@pytest.mark.parametrize("signed_in, removed", [(False, ["work"]), (True, [])])
def test_cancel_takes_back_only_a_row_nobody_signed_in_to(logins, signed_in: bool, removed: list) -> None:
    sign_in = _profile(logins, "claude", managed=True)
    if signed_in:
        sign_in()
    gone: list[str] = []

    async def delete(account_id: str, _request: Any) -> None:
        gone.append(account_id)

    logins.patch.setattr(provider_account_removal_routes, "delete_provider_account", delete)
    logins.client.post(f"{BASE}/claude/finish", json={})
    assert gone == [], "only the row the panel names"
    BOOK.note_created(logins.state_dir, "claude", "work")
    logins.client.post(f"{BASE}/claude/finish", json={"created_account_id": "work"})
    assert gone == removed



def test_r1_a_switch_the_panel_did_not_see_never_writes_over_the_saved_login(agy) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "older", LIVE: "blob-a"})
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.keychain[LIVE] = "blob-b"
    state = agy.post("sign-in")
    assert agy.keychain[copy_of(A)] == "older", "B's login is not saved as A's"
    assert (state["next"], state["reason"], state["other_name"]) == ("wait_sign_in", "save_unsure", A)
    again = agy.post("sign-in")
    agy.report("b@example.com")
    assert again["session_id"] == "ses_1" and agy.closed == [], "trying again reads it afresh in a new terminal"
    assert agy.state()["login_name"] == "b@example.com" and agy.keychain[copy_of(A)] == "older"


def test_r1_trying_the_save_again_after_the_switch_saves_the_held_login(agy, caplog, capsys) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "older", LIVE: "blob-a"})
    agy.post("sign-in")
    agy.report("a@example.com")
    real = agy_accounts.keychain_write.write_item
    agy.patch.setattr(agy_accounts.keychain_write, "write_item", _locked)
    answers = [agy.post("sign-in")]
    assert answers[0]["reason"] == "save_failed"
    agy.patch.setattr(agy_accounts.keychain_write, "write_item", real)
    agy.keychain[LIVE] = "blob-b"
    answers.append(agy.post("sign-in"))
    assert (answers[1]["reason"], agy.keychain[copy_of(A)]) == ("already_added", "blob-a")
    said = json.dumps(answers) + (agy.state_dir / BOOK_FILE).read_text() + caplog.text + "".join(capsys.readouterr())
    assert "blob-a" not in said, "the held login is in no answer, file or log"


def test_r1_a_restart_forgets_the_held_login_and_says_so(agy) -> None:
    listed(agy, A)
    agy.post("sign-in")
    _restart(agy, "ses_0", "adopted:carnivore_agy")
    agy.report("a@example.com", ago=0.0)
    assert agy.post("sign-in")["reason"] == "save_unsure" and copy_of(A) not in agy.keychain


@pytest.mark.parametrize("step", ["finish", "sign-in"])
def test_r3_an_antigravity_session_past_signing_in_is_never_closed(agy, step: str) -> None:
    listed(agy, A)
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.post("sign-in")
    real = time.time
    agy.patch.setattr(time, "time", lambda: real() + 86400.0)
    agy.report("a@example.com", ago=86400.0)
    agy.post(step)
    assert agy.closed == []
    assert len(agy.manager._registry.sessions) == (2 if step == "sign-in" else 1)


def test_r3_a_terminal_that_never_signed_in_is_closed(agy) -> None:
    agy.keychain[LIVE] = None
    agy.post("sign-in")
    agy.post("finish")
    assert agy.closed == ["ses_0"]


@pytest.mark.parametrize("folder, can_replace", [("~/.codex", False), ("/p/own", True)])
def test_r4_an_expired_reading_is_not_signed_out(logins, folder: str, can_replace: bool) -> None:
    listed(logins, "work", provider="codex", codex_home=folder)
    logins.ledger("expired")
    state = logins.client.post(f"{BASE}/codex/sign-in", json={"account_id": "work"}).json()
    assert (state["signed_in"], state["next"], logins.opened) == ("unknown", "check_again", [])
    logins.client.post(f"{BASE}/codex/sign-in", json={"account_id": "work", "replace": True})
    assert (state["can_replace"], logins.opened) == (can_replace, ["work"] if can_replace else [])


def test_r5_the_panels_own_terminal_is_believed_over_a_busy_session(agy) -> None:
    listed(agy, A)
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.post("sign-in")
    agy.keychain[LIVE] = "blob-b"
    agy.report("b@example.com", ago=-2.0)
    agy.report("a@example.com", pid=7007, ago=-3.0)
    assert agy.post("add")["account_id"] == B and agy.keychain[copy_of(B)] == "blob-b"


def test_finish_removes_no_row_this_add_did_not_create(logins) -> None:
    _profile(logins, "claude", managed=True)
    gone: list[str] = []

    async def delete(account_id: str, _request: Any) -> None:
        gone.append(account_id)

    logins.patch.setattr(provider_account_removal_routes, "delete_provider_account", delete)
    logins.client.post(f"{BASE}/claude/finish", json={"created_account_id": "work"})
    assert gone == []


def test_finish_takes_back_the_row_the_server_saw_created_here(logins) -> None:
    import asyncio

    from src.core.provider_ledger import managed_profiles
    from src.models.provider_ledger import ProviderAccountWrite

    folder = logins.home / "new"
    logins.patch.setattr(managed_profiles, "ensure_managed_dir", lambda _id: str(folder))
    gone: list[str] = []

    async def delete(account_id: str, _request: Any) -> None:
        gone.append(account_id)

    logins.patch.setattr(provider_account_removal_routes, "delete_provider_account", delete)
    body = ProviderAccountWrite(name="new", provider="claude", managed=True)
    asyncio.run(provider_ledger_routes.put_provider_account("new", body))
    forget()
    logins.client.post(f"{BASE}/claude/finish", json={"created_account_id": "new"})
    assert gone == ["new"]
    asyncio.run(provider_ledger_routes.put_provider_account("new", body))
    logins.client.post(f"{BASE}/claude/finish", json={"created_account_id": "new"})
    assert gone == ["new"], "a second write over the same row creates nothing"
