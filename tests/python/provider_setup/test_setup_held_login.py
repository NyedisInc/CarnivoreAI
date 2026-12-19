
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from src.api import session_crud_routes
from src.core.agy import auto_capture, install as agy_install
from src.core.attention import agy_conversation
from src.core.claude_resume_argv import ProcessRow
from src.core import tmux_one_shot
from src.core.provider_setup import terminal_state
from src.core.provider_setup.attempts import BOOK, SIGN_IN_TIMEOUT_SECONDS
from src.core.sessions.pane_write import deliver_to_pane
from src.core.tmux_backend import TmuxBackend
from src.core.tmux_control import route as control_route

from .conftest import BASE
from .test_setup_safety import LIVE, A, B, _locked, _restart, agy, agy_accounts, copy_of, listed  # noqa: F401


def _held() -> Any:
    return BOOK.of("antigravity").held



@pytest.mark.parametrize("skip", [False, True])
def test_s1_the_held_login_goes_once_it_is_saved_or_skipped(agy, skip: bool) -> None:
    listed(agy, A)
    agy.post("sign-in")
    agy.report("a@example.com")
    if skip:
        agy.patch.setattr(agy_accounts.keychain_write, "write_item", _locked)
        assert agy.post("sign-in")["reason"] == "save_failed" and _held() == "blob-a", "still needed to try again"
    agy.post("sign-in", {"replace": skip})
    assert _held() is None


@pytest.mark.parametrize("unattended", [False, True])
def test_s1_the_held_login_goes_once_an_account_is_added(agy, unattended: bool) -> None:
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.state()
    agy.keychain[LIVE] = "blob-b"
    agy.report("b@example.com", ago=-2.0)
    added = auto_capture.capture_if_armed(agy.config, agy.state_dir) if unattended else agy.post("add")["account_id"]
    assert (added, _held()) == (B, None)


def test_s1_a_terminal_that_could_not_open_leaves_no_held_login(agy) -> None:
    async def refuse(*_a: Any) -> None:
        raise HTTPException(status_code=500, detail="no")

    agy.patch.setattr(session_crud_routes, "create_session", refuse)
    assert agy.client.post(f"{BASE}/antigravity/sign-in", json={}).status_code == 500
    assert _held() is None


def test_s1_the_held_login_goes_after_half_an_hour_with_the_panel_closed(agy) -> None:
    timers: list = []
    real = asyncio.BaseEventLoop.call_later

    def later(loop: Any, delay: float, callback: Any, *args: Any, **extra: Any) -> Any:
        if delay == SIGN_IN_TIMEOUT_SECONDS:
            timers.append(lambda: callback(*args))
        return real(loop, delay, callback, *args, **extra)

    agy.patch.setattr(asyncio.BaseEventLoop, "call_later", later)
    agy.post("sign-in")
    assert _held() == "blob-a" and len(timers) == 1
    agy.post("finish")
    agy.post("sign-in")
    timers[0]()
    assert _held() == "blob-a", "an older sign-in's timer leaves the newer one alone"
    timers[1]()
    assert _held() is None



def _log(bench: Any, body: str | None) -> None:
    folder = bench.state_dir / "log"
    folder.mkdir(exist_ok=True)
    path: Path = folder / "cli-1.log"
    path.write_text(body or "")
    bench.patch.setattr(agy_conversation, "open_file_path", lambda _pid, _fd: None if body is None else str(path))


def _send(bench: Any, session_id: str, text: str, how: str = "input") -> None:
    async def delivered(*_a: Any, **_k: Any) -> bytes:
        return b""

    bench.patch.setattr(control_route, "write", delivered)
    bench.patch.setattr(tmux_one_shot, "paste_and_submit", delivered)
    backend = object.__new__(TmuxBackend)
    backend._running, backend.tmux_session = True, bench.manager._registry.sessions[session_id].tmux_session
    if how == "paste":
        asyncio.run(backend.paste_and_submit(text))
    else:
        asyncio.run(deliver_to_pane(backend, SimpleNamespace(last_activity=None), session_id, text.encode(), what=how))


def _miss(bench: Any, number: int) -> dict:
    bench.post("sign-in")
    bench.keychain[LIVE] = f"renewed-{number}"
    bench.report("a@example.com", ago=-float(number))
    return bench.post("sign-in")


def test_s2_a_login_renewed_at_every_launch_leads_to_going_on_without_it_and_leaves_one_session(agy) -> None:
    listed(agy, A)
    _log(agy, "started\n")
    assert _miss(agy, 1)["reason"] == "save_unsure"
    assert _miss(agy, 2)["reason"] == "save_unsure_again"
    assert _miss(agy, 3)["reason"] == "save_unsure_again"
    assert agy.closed == ["ses_0", "ses_1"], "its own unused sessions do not pile up"
    assert agy.post("sign-in", {"replace": True})["reason"] == "switch_unsaved"
    assert copy_of(A) not in agy.keychain


@pytest.mark.parametrize("why", ["input", "command", "paste", "sent", "no log", "restarted"])
def test_s2_a_session_that_was_used_or_cannot_be_measured_is_left_open(agy, why: str) -> None:
    listed(agy, A)
    sent = "Forwarding user message to conversation 01234567-89ab-cdef-0123-456789abcdef\n"
    _log(agy, None if why == "no log" else sent if why == "sent" else "started\n")
    _miss(agy, 1)
    if why in ("input", "command", "paste"):
        _send(agy, "ses_0", "!npm run dev", why)
    if why == "restarted":
        _restart(agy, "ses_0", "adopted:carnivore_agy")
    agy.post("sign-in")
    assert agy.closed == []


def test_s2_what_the_terminal_reports_by_itself_is_not_typing(agy) -> None:
    listed(agy, A)
    _log(agy, "started\n")
    _miss(agy, 1)
    _send(agy, "ses_0", "\x1b[I\x1b[?1;2c\x1b[<35;10;4M\x1b[12;40R")
    agy.post("sign-in")
    assert agy.closed == ["ses_0"]



def test_s3_an_old_session_alone_never_names_the_account_to_add(agy) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "blob-a-old", LIVE: "blob-a"})
    agy.patch.setattr(terminal_state, "list_process_table", lambda: [ProcessRow(7007, 1, "/x/agy")])
    agy.report("b@example.com", pid=7007, ago=5.0)
    state = agy.post("add")
    assert copy_of(B) not in agy.keychain, "A's login is not filed under B"
    assert (state["next"], state["reason"], state["login_name"]) == ("sign_in", "login_seen", "b@example.com")


def test_s3_somebody_already_signed_in_is_added_from_the_terminal_the_panel_opens(agy) -> None:
    agy.keychain[LIVE] = "blob-b"
    agy.report("b@example.com", pid=7007, ago=5.0)
    assert agy.state()["next"] == "sign_in"
    agy.post("sign-in")
    agy.report("b@example.com")
    assert agy.state()["reason"] == "unlisted_waiting", "no /logout and no second sign-in: the login that is there is offered"
    assert agy.post("add")["account_id"] == B and agy.keychain[copy_of(B)] == "blob-b"
    assert agy.closed == []



def test_t2_a_login_found_at_opening_is_added_only_while_it_is_still_the_one_held(agy) -> None:
    listed(agy, A)
    agy.keychain.update({copy_of(A): "blob-a", LIVE: "blob-b"})
    agy.post("sign-in")
    agy.report("b@example.com")
    agy.state()
    agy.keychain[LIVE] = "blob-a-renewed"
    state = agy.post("add")
    assert copy_of(B) not in agy.keychain, "A's login is not filed under B"
    assert (state["next"], state["reason"], state["login_name"]) == ("sign_in", "login_moved", "b@example.com")
    agy.keychain[LIVE] = "blob-b"
    assert agy.post("sign-in")["session_id"] == "ses_1"
    agy.report("b@example.com", ago=-2.0)
    assert agy.post("add")["account_id"] == B and agy.keychain[copy_of(B)] == "blob-b"


def test_t2_a_login_that_arrived_after_a_refusal_is_still_added(agy) -> None:
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.keychain[LIVE] = "blob-b"
    assert agy.post("add")["reason"] == "login_moved"
    agy.report("b@example.com", ago=-2.0)
    assert agy.state()["reason"] == "signed_in_here"
    assert agy.post("add")["account_id"] == B


def test_t3_an_unreadable_process_list_is_said_and_opens_nothing(agy) -> None:
    good = terminal_state.list_process_table
    agy.report("b@example.com", pid=7007, ago=5.0)
    agy.patch.setattr(terminal_state, "list_process_table", lambda: None)
    for body in ({}, {"replace": True}):
        state = agy.post("sign-in", body)
        assert (state["next"], state["reason"], len(agy.manager._registry.sessions)) == ("wait_check", "processes_unreadable", 0)
    agy.patch.setattr(terminal_state, "list_process_table", good)
    agy.post("sign-in")
    agy.patch.setattr(terminal_state, "list_process_table", lambda: None)
    BOOK.of("antigravity").sign_in.started_at -= SIGN_IN_TIMEOUT_SECONDS + 60.0
    assert agy.state()["reason"] == "processes_unreadable", "after half an hour too, not back to the start"
    agy.post("sign-in")
    assert len(agy.manager._registry.sessions) == 1
    agy.patch.setattr(terminal_state, "list_process_table", good)
    assert agy.state()["reason"] != "processes_unreadable", "the next good read carries on"


def test_t4_an_old_report_does_not_hide_the_status_line_problem(agy) -> None:
    agy.report("b@example.com", pid=7007, ago=86400.0)
    agy.patch.setattr(agy_install, "owner_statusline", lambda: True)
    assert (agy.state()["next"], agy.state()["reason"]) == ("check_again", "owner_statusline")
    agy.post("sign-in", {"replace": True})
    assert len(agy.manager._registry.sessions) == 0
