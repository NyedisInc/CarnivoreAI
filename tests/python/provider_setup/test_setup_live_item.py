
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from src.core.agy import auto_capture
from src.core.claude_resume_argv import ProcessRow
from src.core.provider_setup import terminal_state
from src.core.provider_setup.attempts import BOOK
from src.core.tmux_backend import TmuxBackend

from .test_setup_held_login import _log
from .test_setup_safety import A, B, agy, copy_of, listed  # noqa: F401

NEW, OLD = ("gemini", "antigravity-unified"), ("gemini", "antigravity")


def _step(state: dict) -> tuple:
    return state["next"], state["reason"]


def test_the_whole_add_with_only_the_unified_item_and_an_older_open_session(agy) -> None:  # noqa: F811
    agy.keychain.clear()
    agy.keychain[NEW] = "blob-a"
    agy.patch.setattr(terminal_state, "list_process_table",
                      lambda: [ProcessRow(4242, 1, "-zsh"), ProcessRow(5001, 4242, "/x/agy"), ProcessRow(7007, 1, "/x/agy")])
    agy.report("a@example.com", pid=7007, ago=5.0)
    assert _step(agy.state()) == ("sign_in", "login_seen")
    assert agy.post("sign-in")["session_id"] == "ses_0"
    agy.report("a@example.com")
    assert _step(agy.state()) == ("wait_sign_in", "unlisted_waiting")
    state = agy.post("add")
    assert _step(state) == ("done", "added") and state["account_id"] == A
    assert agy.keychain == {NEW: "blob-a", copy_of(A): "blob-a"}


@pytest.mark.parametrize("items, saved", [((OLD,), "antigravity"), ((NEW, OLD), "antigravity-unified")], ids=["only old", "both"])
def test_the_add_copies_the_item_agy_uses(agy, items: tuple, saved: str) -> None:  # noqa: F811
    agy.keychain.clear()
    agy.keychain.update({item: item[1] for item in items})
    agy.post("sign-in")
    agy.report("a@example.com")
    assert agy.post("add")["account_id"] == A and agy.keychain[copy_of(A)] == saved


def test_nothing_is_offered_while_no_live_login_is_found(agy) -> None:  # noqa: F811
    agy.keychain.clear()
    agy.post("sign-in")
    agy.report("a@example.com")
    state = agy.state()
    assert _step(state) == ("wait_sign_in", "no_live_login") and state["signed_in"] == "unknown"
    assert _step(agy.post("add")) == ("wait_sign_in", "no_live_login") and agy.keychain == {}
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) is None and auto_capture.armed(), "agy may still be storing it"
    assert agy.post("sign-in")["session_id"] == "ses_1", "the button opens antigravity again"
    agy.keychain[NEW] = "blob-a"
    agy.report("a@example.com", ago=-2.0)
    assert _step(agy.state()) == ("add", "signed_in_here")
    assert agy.post("add")["account_id"] == A


@pytest.mark.parametrize("status", [51, "timeout"])
def test_a_keychain_that_refuses_is_said_and_is_not_signed_out(agy, status: Any) -> None:  # noqa: F811
    agy.keychain.clear()
    agy.keychain[NEW] = "blob-a"
    agy.denied[NEW] = status
    for body in ({}, {"replace": True}):
        state = agy.post("sign-in", body)
        assert _step(state) == ("check_again", "live_unreadable") and state["signed_in"] == "unknown"
    assert _step(agy.state()) == ("check_again", "live_unreadable") and not agy.manager._registry.sessions, "nothing was opened"
    agy.denied.clear()
    assert _step(agy.state()) == ("sign_in", "sign_in_needed"), "check again is all it takes"
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.denied[NEW] = status
    assert _step(agy.post("add")) == ("check_again", "live_unreadable") and copy_of(A) not in agy.keychain
    agy.denied.clear()
    assert agy.post("add")["account_id"] == A



def _renewed(bench: Any, number: int, email: str = "a@example.com") -> dict:
    bench.post("sign-in")
    bench.keychain[OLD] = f"renewed-{number}"
    bench.report(email, ago=0.0)
    return bench.post("add")


def test_u1_a_login_renewed_at_every_launch_can_be_added_anyway(agy) -> None:  # noqa: F811
    assert _step(_renewed(agy, 1)) == ("sign_in", "login_moved")
    assert agy.post("add", {"anyway": True})["reason"] == "login_moved", "not after one"
    assert _step(_renewed(agy, 2)) == ("add", "login_moved_again")
    assert agy.post("add")["reason"] == "login_moved_again", "only the person's own word adds it"
    assert agy.post("add", {"anyway": True})["account_id"] == A and agy.keychain[copy_of(A)] == "renewed-2"


def test_u1_two_different_logins_are_not_twice_in_a_row(agy) -> None:  # noqa: F811
    _renewed(agy, 1)
    assert _step(_renewed(agy, 2, "b@example.com")) == ("sign_in", "login_moved")


def test_u1_anyway_never_files_one_accounts_login_under_another(agy) -> None:  # noqa: F811
    listed(agy, A)
    _renewed(agy, 1, "b@example.com")
    _renewed(agy, 2, "b@example.com")
    agy.keychain.update({OLD: "blob-a", copy_of(A): "blob-a"})
    assert agy.post("add", {"anyway": True})["reason"] == "login_changed" and copy_of(B) not in agy.keychain


def test_u2_a_renamed_session_is_the_persons_even_when_it_is_renamed_back(agy) -> None:  # noqa: F811
    listed(agy, A)
    _log(agy, "started\n")
    agy.post("sign-in")
    agy.keychain[OLD] = "renewed"
    agy.report("a@example.com")
    assert agy.post("sign-in")["reason"] == "save_unsure"

    async def done(*_a: Any, **_k: Any) -> tuple:
        return 0, b"", b""

    backend = object.__new__(TmuxBackend)
    backend._running, backend.socket_name, backend._run_tmux = True, "test", done
    first = backend.tmux_session = agy.manager._registry.sessions["ses_0"].tmux_session
    asyncio.run(backend.rename_session("carnivore_mine"))
    asyncio.run(backend.rename_session(first))
    agy.post("sign-in")
    assert agy.closed == []


def test_u4_with_no_login_held_the_terminal_is_opened_again_straight_away(agy) -> None:  # noqa: F811
    agy.post("sign-in")
    agy.report("a@example.com")
    assert agy.state()["reason"] == "unlisted_waiting"
    BOOK.of("antigravity").drop_held()
    assert _step(agy.state()) == ("wait_sign_in", "login_unheld")
    assert agy.post("sign-in")["session_id"] == "ses_1"
    agy.report("a@example.com", ago=-2.0)
    assert agy.post("add")["account_id"] == A



def _arrives_as_b(bench: Any) -> None:
    listed(bench, A)
    bench.keychain.update({copy_of(A): "blob-a", OLD: "blob-a"})
    bench.post("sign-in")
    bench.report("a@example.com")
    assert bench.state()["reason"] == "save_login"
    bench.post("sign-in")
    bench.keychain[OLD] = "blob-b"
    bench.report("b@example.com", ago=-2.0)


def _another_agy(agy: Any) -> None:
    agy.patch.setattr(terminal_state, "list_process_table",
                      lambda: [ProcessRow(4242, 1, "-zsh"), ProcessRow(5001, 4242, "/x/agy"), ProcessRow(7007, 1, "/x/agy")])


def test_w2_a_login_agy_stores_twice_is_added_while_no_other_agy_is_open(agy) -> None:  # noqa: F811
    _arrives_as_b(agy)
    assert agy.state()["reason"] == "signed_in_here"
    agy.keychain[OLD] = "blob-b-again"
    assert agy.post("add")["account_id"] == B and agy.keychain[copy_of(B)] == "blob-b-again"


def test_w2_the_unattended_add_takes_the_newest_one_too(agy) -> None:  # noqa: F811
    _arrives_as_b(agy)
    assert agy.state()["reason"] == "signed_in_here"
    agy.keychain[OLD] = "blob-b-again"
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) == B and agy.keychain[copy_of(B)] == "blob-b-again"


def test_w2_another_agy_that_was_open_once_still_counts(agy) -> None:  # noqa: F811
    alone = terminal_state.list_process_table
    _arrives_as_b(agy)
    agy.state()
    _another_agy(agy)
    agy.state()
    agy.patch.setattr(terminal_state, "list_process_table", alone)
    agy.keychain[OLD] = "a-renewed"
    assert _step(agy.post("add")) == ("sign_in", "login_moved") and copy_of(B) not in agy.keychain


def test_v7_a_login_that_changed_after_the_new_account_was_seen_is_not_saved(agy) -> None:  # noqa: F811
    _another_agy(agy)
    _arrives_as_b(agy)
    assert agy.state()["reason"] == "signed_in_here"
    agy.keychain[OLD] = "a-renewed"
    assert _step(agy.post("add")) == ("sign_in", "login_moved") and copy_of(B) not in agy.keychain
    agy.keychain[OLD] = "blob-b"
    agy.post("sign-in")
    agy.report("b@example.com", ago=-4.0)
    assert agy.post("add")["account_id"] == B, "opened again, it looks once more"


def test_v7_the_unattended_add_holds_to_the_same_login(agy) -> None:  # noqa: F811
    _another_agy(agy)
    _arrives_as_b(agy)
    assert agy.state()["reason"] == "signed_in_here"
    agy.keychain[OLD] = "a-renewed"
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) is None and copy_of(B) not in agy.keychain
    agy.keychain[OLD] = "blob-b"
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) == B and agy.keychain[copy_of(B)] == "blob-b"


def test_v7_a_name_shown_before_its_login_is_stored_is_waited_for(agy) -> None:  # noqa: F811
    agy.post("sign-in")
    agy.report("a@example.com")
    agy.state()
    agy.report("b@example.com", ago=-2.0)
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) is None and copy_of(B) not in agy.keychain, "still a's login"
    agy.keychain[OLD] = "blob-b"
    assert auto_capture.capture_if_armed(agy.config, agy.state_dir) == B and agy.keychain[copy_of(B)] == "blob-b"


def test_v8_anyway_adds_only_the_login_of_the_second_refusal(agy) -> None:  # noqa: F811
    _renewed(agy, 1)
    assert _renewed(agy, 2)["reason"] == "login_moved_again"
    agy.keychain[OLD] = "somebody-else"
    assert _step(agy.post("add", {"anyway": True})) == ("add", "login_moved_again") and copy_of(A) not in agy.keychain
    assert agy.post("add", {"anyway": True})["account_id"] == A, "the person was asked again about the login there is now"


def test_v9_an_add_that_cannot_compare_with_the_saved_logins_saves_nothing(agy) -> None:  # noqa: F811
    _arrives_as_b(agy)
    agy.denied[copy_of(A)] = 51
    assert _step(agy.post("add")) == ("add", "add_failed") and copy_of(B) not in agy.keychain


def test_a_seen_login_is_dropped_after_half_an_hour_and_never_printed() -> None:
    from src.core.provider_setup.attempts import ProviderAttempts

    async def run() -> None:
        kept = ProviderAttempts()
        kept.hold(None, seconds=0.01)
        kept.see("agy-x", "secret-blob")
        assert kept.still_seen("agy-x", "secret-blob") and "secret-blob" not in repr(kept)
        await asyncio.sleep(0.05)
        assert kept.seen is None and not kept.still_seen("agy-x", "secret-blob")

    asyncio.run(run())
