
from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import provider_ledger_routes
from src.api.auth import require_auth
from src.config import settings
from src.core import claude_resume_argv
from src.core.account_switch import agy_rotate, store
from src.core.agy import accounts as agy, state as agy_state
from src.core.claude_resume_argv import ProcessRow
from src.core.pack.relay import keychain_write
from src.core.provider_ledger import keychain
from tests.python.provider_setup.conftest import fake_security

LIVE, OTHER_LIVE = ("gemini", "antigravity-unified"), ("gemini", "antigravity")
A, B, C = (f"agy-{one}-example-com" for one in "abc")


def copy_of(account_id: str) -> tuple:
    return ("Carnivore agy login", account_id)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    items = {LIVE: "A-new", copy_of(A): "A-old", copy_of(B): "B-copy", copy_of(C): "C-copy"}
    denied: dict = {}
    w = SimpleNamespace(items=items, denied=denied, table=[ProcessRow(1, 0, "/sbin/launchd")], after_write=None, state=tmp_path, config=tmp_path / "config.json")

    def write(service: str, blob: str, *, account: str, update: bool, plain: bool = False) -> None:
        items[(service, account)] = blob
        if w.after_write:
            w.after_write((service, account))

    def pointer(value: Optional[str] = "") -> Optional[str]:
        if value != "":
            store.set_active(w.config, "antigravity", value)
        return store.read_switch(w.config).active_for("antigravity")

    def report(account: str, pid: int = 70, ago: float = 0.0) -> None:
        (tmp_path / "agy-state").mkdir(exist_ok=True)
        (tmp_path / "agy-state" / f"{pid}.json").write_text(json.dumps({"email": f"{account[4]}@example.com", "written_at": time.time() - ago}))

    w.config.write_text(json.dumps({"config_version": 7, "provider_accounts": {"accounts": [
        {"id": one, "name": one, "provider": "antigravity"} for one in (A, B, C)]}}))
    monkeypatch.setattr(keychain, "subprocess", fake_security(items, denied))
    monkeypatch.setattr(keychain_write, "write_item", write)
    monkeypatch.setattr(claude_resume_argv, "list_process_table", lambda *_a, **_k: w.table)
    for name in ("src.core.agy.login_swap", "src.api.provider_setup.agy_switch_refusal"):
        try:
            monkeypatch.setattr(f"{name}.list_process_table", lambda *_a, **_k: w.table)
        except (ImportError, AttributeError):
            pass
    monkeypatch.setattr("src.core.agy.install.ensure_installed", lambda *_a, **_k: "current")
    monkeypatch.setattr("src.core.agy.profile.ensure_agy_profile", lambda *_a, **_k: False)
    w.pointer, w.report = pointer, report
    w.swap = lambda target: agy_rotate.activate_account(w.config, target, state_dir=tmp_path)
    pointer(A)
    report(A, pid=60)
    return w


def refused(world: Any, target: str = B) -> str:
    before, pointer = dict(world.items), world.pointer()
    with pytest.raises(agy.AgyAccountError) as err:
        world.swap(target)
    assert world.items == before and world.pointer() == pointer
    return err.value.code



def test_v1_a_switch_saves_the_newest_login_first(world) -> None:
    order: list = []
    world.after_write = lambda item: order.append((item, world.pointer()))
    world.swap(B)
    assert order == [(copy_of(A), A), (LIVE, A)] and world.pointer() == B
    assert world.items == {LIVE: "B-copy", copy_of(A): "A-new", copy_of(B): "B-copy", copy_of(C): "C-copy"}


@pytest.mark.parametrize("stop", ["read-back", "pointer"])
def test_v1_a_half_finished_switch_can_be_pressed_again(world, stop: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(item: tuple) -> None:
        if item == LIVE and stop == "read-back":
            raise keychain_write.KeychainWriteError("not_verified")

    world.after_write = broken
    with monkeypatch.context() as patch:
        if stop == "pointer":
            def no_disk(*_a: Any, **_k: Any) -> None:
                raise OSError("disk full")

            patch.setattr(store, "set_active", no_disk)
        with pytest.raises((agy.AgyAccountError, OSError)):
            world.swap(B)
    world.after_write = None
    assert world.items[LIVE] == "B-copy" and world.pointer() == A
    world.swap(B)
    assert world.items[copy_of(A)] == "A-new" and world.items[LIVE] == "B-copy" and world.pointer() == B


def test_v1_two_switches_at_once_do_not_act_on_the_same_old_pointer(world, monkeypatch: pytest.MonkeyPatch) -> None:
    real, entered, go = agy.swap_lock, threading.Event(), threading.Event()

    def slow(state_dir: Path) -> Any:
        if threading.current_thread().name == "second":
            entered.set()
            go.wait(10)
        return real(state_dir)

    monkeypatch.setattr(agy, "swap_lock", slow)
    second = threading.Thread(target=lambda: world.swap(B), name="second")
    second.start()
    assert entered.wait(10)
    world.swap(C)
    world.report(C)
    world.items[LIVE] = "C-renewed"
    go.set()
    second.join(10)
    assert world.items[copy_of(A)] == "A-new" and world.items[copy_of(C)] == "C-renewed" and world.pointer() == B


@pytest.mark.parametrize("which", [A, B, C])
@pytest.mark.parametrize("status", [51, "timeout"])
def test_v1_a_copy_that_cannot_be_read_stops_before_any_write(world, which: str, status: Any) -> None:
    world.denied[copy_of(which)] = status
    assert refused(world) == "copy_unreadable"


def test_v1_a_current_account_without_a_copy_gets_one(world) -> None:
    del world.items[copy_of(A)]
    world.swap(B)
    assert world.items[copy_of(A)] == "A-new" and world.pointer() == B


@pytest.mark.parametrize("pointer", [None, "agy-gone-example-com"])
def test_v1_with_no_current_account_an_unsaved_login_is_not_overwritten(world, pointer: Optional[str]) -> None:
    world.pointer(pointer)
    assert refused(world) == "live_not_saved"
    world.items[LIVE] = "C-copy"
    world.swap(B)
    assert world.pointer() == B and world.items[copy_of(C)] == "C-copy", "a login that is saved somewhere is safe"


def test_v1_use_on_the_account_in_use_changes_nothing(world) -> None:
    before = dict(world.items)
    world.swap(A)
    assert world.items == before and world.pointer() == A


def test_a_target_without_a_copy_is_refused(world) -> None:
    del world.items[copy_of(B)]
    assert refused(world) == "no_copy"



def test_v2_a_switch_waits_while_any_agy_runs(world) -> None:
    world.table = [ProcessRow(1, 0, "/sbin/launchd"), ProcessRow(70, 1, "/x/bin/agy --model m")]
    assert refused(world) == "running"
    world.table = None
    assert refused(world) == "processes_unreadable"


@pytest.mark.parametrize("closed", [False, True], ids=["file still there", "closed and pruned"])
def test_v2_a_login_somebody_else_left_is_not_filed_under_the_current_account(world, closed: bool) -> None:
    world.items[LIVE] = "C-by-hand"
    world.report(A, pid=69, ago=60.0)
    world.report(C)
    if closed:
        assert agy_state.prune(world.state, {1}) == 3
    assert refused(world) == "live_other_account"
    world.report(A, pid=71, ago=-5.0)
    assert refused(world) == "live_other_account", "a drawing that is newer says nothing about who saved last"


def add_as(world: Any, account: str) -> None:
    agy_rotate.capture_account(world.config, report=lambda: {"email": f"{account[4]}@example.com", "written_at": time.time()},
                               proof=lambda *_a: True, state_dir=world.state)


def test_w1_an_idle_session_of_another_account_that_renewed_last_is_not_filed_under_the_current_one(world) -> None:
    running = [ProcessRow(60, 1, "/x/agy"), ProcessRow(70, 1, "/x/agy")]
    world.report(A, pid=60, ago=64800.0)
    world.table = running
    world.items[LIVE] = "B-new"
    world.report(B, pid=70)
    add_as(world, B)
    assert world.pointer() == B and world.items[copy_of(B)] == "B-new"
    world.items[LIVE] = "A-renewed"
    world.table = [ProcessRow(1, 0, "/sbin/launchd")]
    assert refused(world, A) == "live_other_account" and world.items[copy_of(B)] == "B-new"
    add_as(world, A)
    world.report(A, pid=80)
    world.items[LIVE] = "A-renewed-again"
    world.swap(B)
    assert world.items[LIVE] == "B-new" and world.items[copy_of(A)] == "A-renewed-again" and world.pointer() == B


def test_w1_a_session_that_closed_before_the_login_was_proven_does_not_count(world) -> None:
    world.report(C, pid=69)
    world.items[LIVE] = "A-newer"
    add_as(world, A)
    world.report(A, pid=71)
    world.items[LIVE] = "A-newest"
    world.swap(B)
    assert world.items[copy_of(A)] == "A-newest"
    world.report(B, pid=72)
    world.items[LIVE] = "B-renewed"
    world.swap(A)
    assert world.items[copy_of(B)] == "B-renewed", "a finished switch is proof too, so a's own earlier session is in the past"


def test_w1_there_is_one_closed_record_per_account_stamped_when_it_was_last_alive(world) -> None:
    world.report(A, pid=69, ago=9000.0)
    world.report(B, pid=70, ago=9000.0)
    began = time.time() - 1.0
    agy_state.prune(world.state, {1, 70})
    agy_state.prune(world.state, {1})
    kept = {p.name: p.stat().st_mtime for p in (world.state / "agy-state" / "closed").iterdir()}
    assert set(kept) == {A, B} and min(kept.values()) >= began


def test_w1_a_capture_that_believed_any_session_is_not_proof(world) -> None:
    world.report(C, pid=69, ago=9000.0)
    agy_rotate.capture_account(world.config, state_dir=world.state)
    world.items[LIVE] = "A-or-C"
    assert refused(world) == "live_other_account"


def test_no_report_at_all_is_not_proof(world) -> None:
    (world.state / "agy-state" / "60.json").rename(world.state / "elsewhere")
    assert refused(world) == "live_other_account"


def test_w3_an_agy_that_opens_before_the_live_write_stops_it(world) -> None:
    def opens(item: tuple) -> None:
        world.table = [ProcessRow(70, 1, "/x/agy")]

    world.after_write = opens
    with pytest.raises(agy.AgyAccountError) as err:
        world.swap(B)
    assert err.value.code == "running" and world.items[LIVE] == "A-new" and world.pointer() == A


def test_w3_an_agy_that_opened_during_the_live_write_is_said(world, press) -> None:
    def opens(item: tuple) -> None:
        if item == LIVE:
            world.table = [ProcessRow(70, 1, "/x/agy")]

    world.after_write = opens
    detail = press().json()["detail"]
    assert detail["code"] == "agy_may_not_hold" and "may not have held" in detail["detail"]
    assert world.pointer() == B and world.items[LIVE] == "B-copy" and world.items[copy_of(A)] == "A-new"


def test_v4_v6_no_live_item_or_two_is_never_guessed(world) -> None:
    world.items[OTHER_LIVE] = "stale"
    assert refused(world) == "two_live_logins"
    del world.items[OTHER_LIVE], world.items[LIVE]
    assert refused(world) == "no_live_login"



@pytest.fixture
def press(world, monkeypatch: pytest.MonkeyPatch) -> Any:
    info = SimpleNamespace(tmux_session="carnivore_x", label="site work", host_id=None, session=SimpleNamespace(id="ses_1", pty_pid=60))

    async def infos() -> list:
        return [info]

    app = FastAPI()
    app.dependency_overrides[require_auth] = lambda: "test"
    app.include_router(provider_ledger_routes.router, prefix="/api/v1")
    app.state.session_manager = SimpleNamespace(list_session_infos=infos)
    monkeypatch.setattr(settings, "auth_config_file", str(world.config))
    monkeypatch.setattr(type(settings), "get_state_dir", lambda _self: world.state)
    client = TestClient(app)
    return lambda: client.post(f"/api/v1/provider-ledger/accounts/{B}/activate")


def test_v2_the_refusal_names_every_session_to_close(world, press) -> None:
    world.table = [ProcessRow(60, 1, "-zsh"), ProcessRow(61, 60, "/x/agy"), ProcessRow(62, 61, "/x/agy helper"), ProcessRow(70, 1, "agy")]
    answer = press()
    detail = answer.json()["detail"]
    assert answer.status_code == 409 and detail["code"] == "agy_running" and detail["sessions"] == ["site work"]
    assert detail["detail"].endswith("switch: site work, antigravity outside carnivore (process 70)") and "undo the switch" in detail["detail"]


def test_every_refusal_has_its_own_sentence(world, press) -> None:
    from src.api.provider_setup.agy_switch_refusal import SENTENCES

    assert len(set(SENTENCES.values())) == len(SENTENCES) and not any("_" in text for text in SENTENCES.values())
    world.denied[copy_of(C)] = 51
    assert press().json()["detail"] == {"code": "agy_copy_unreadable", "detail": SENTENCES["copy_unreadable"]}



def test_v9_another_copy_that_cannot_be_read_is_not_taken_as_a_different_login(world) -> None:
    world.denied[copy_of(A)] = 51
    rows = [SimpleNamespace(id=one, provider="antigravity") for one in (A, "agy-new")]
    with pytest.raises(agy.AgyAccountError) as err:
        agy_rotate._refuse_another_login("agy-new", False, "agy-new", rows)
    assert err.value.code == "copy_unreadable"


def test_v10_a_refused_copy_is_not_absent(world) -> None:
    from src.core.agy import ledger

    world.denied[copy_of(A)] = 51
    for ask in (agy.has_copy, agy.forget, agy.read_copy):
        with pytest.raises(agy.AgyAccountError) as err:
            ask(A)
        assert err.value.code == "copy_unreadable"
    assert agy.has_copy("agy-none") is False and agy.forget("agy-none") is False
    assert [ledger.reading_for(world.state, A, seen)["credential_state"] for seen in (True, False, None)] == ["ok", "missing", "error"]


def test_v10_an_account_whose_copy_cannot_be_removed_stays_on_the_list(world, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException
    from src.api import provider_account_removal_routes as removal

    monkeypatch.setattr(settings, "auth_config_file", str(world.config))
    world.denied[copy_of(A)] = 51
    with pytest.raises(HTTPException) as err:
        asyncio.run(removal.delete_provider_account(A, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))))
    assert err.value.status_code == 409 and "stays on the list" in err.value.detail["detail"]
    assert A in world.config.read_text() and world.pointer() == A
