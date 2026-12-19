
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

import pytest
from structlog.testing import capture_logs

from src.core.session_titles import remote_control_reconnect as rc
from src.core.session_titles import remote_control_screen as screen
from src.core.session_titles.live_rename import (
    SOURCE_BRANCH_KEPT,
    SOURCE_BROWSER,
    SOURCE_RETRY,
    LiveRenameFailed,
    LiveRenameNotReady,
)
from src.core.session_titles.transcript_accounts import ACCOUNTS_MULTIPLE, ACCOUNTS_SINGLE, ACCOUNTS_UNKNOWN

SID = "ses_1"
RULE = "─" * 40
PROMPT = "\n".join(["● done", RULE, "❯ ", RULE, "  ? for shortcuts"])
ROWS = ["disconnect", "show_qr", "continue"]
LABELS = {"disconnect": "Disconnect this session", "show_qr": "Show QR code   Scan with your phone to open this session",
          "continue": "Continue"}


def dialog(selected: str) -> str:
    lines = ["● done", "", "  Remote Control", ""]
    lines += [("  ❯ " if row == selected else "    ") + LABELS[row] for row in ROWS]
    return "\n".join(lines + ["", "  ↑/↓ to navigate · enter to select · esc to close"])


class FakePane:

    def __init__(self, *, accounts: str = ACCOUNTS_MULTIPLE, bridge: Optional[str] = "cse_old") -> None:
        self.screen, self.bridge, self.accounts = PROMPT, bridge, accounts
        self.selected = "continue"
        self.typed: List[str] = []
        self.keys: List[Tuple[bytes, str]] = []
        self.refusals: List[Exception] = []
        self.open_dialog_on_command = True
        self.connects = 0

    async def capture(self, session_id: str) -> Optional[str]:
        return self.screen

    async def type_command(self, session_id: str, text: str) -> None:
        if self.refusals:
            raise self.refusals.pop(0)
        self.typed.append(text)
        if text == rc.RC_COMMAND:
            self.selected = "continue"
            self.screen = dialog("continue") if self.open_dialog_on_command else PROMPT
        elif text.startswith(rc.RC_COMMAND + " "):
            self.connects += 1
            self.bridge = f"cse_new{self.connects}"
            self.screen = PROMPT + "\n/remote-control is active"

    async def press(self, session_id: str, key: bytes, expect: Callable[[Optional[str]], bool]) -> bool:
        if not expect(self.screen):
            return False
        self.keys.append((key, screen.classify_menu(self.screen)))
        if key == rc.KEY_UP:
            self.selected = ROWS[(ROWS.index(self.selected) - 1) % len(ROWS)]
            self.screen = dialog(self.selected)
        elif key == rc.KEY_ENTER and self.selected == "disconnect":
            self.bridge, self.screen = None, PROMPT + "\nRemote Control disconnected."
        elif key == rc.KEY_ESCAPE:
            self.screen = PROMPT
        return True

    async def read_bridge(self, session_id: str) -> Tuple[bool, Optional[str]]:
        return True, self.bridge

    async def read_accounts(self, session_id: str) -> str:
        return self.accounts

    def reconnector(self, book: Optional[rc.ReconnectBook] = None, clock: Optional[Callable[[], float]] = None) -> rc.Reconnector:
        async def no_sleep(seconds: float) -> None:
            pass

        ports = rc.ReconnectPorts(capture=self.capture, type_command=self.type_command, press=self.press,
                                  bridge=self.read_bridge, accounts=self.read_accounts, sleep=no_sleep)
        return rc.Reconnector(ports, book or rc.ReconnectBook(), **({"clock": clock} if clock else {}))


async def ask(reconnector: rc.Reconnector, *, name: str = "New Name", previous: Optional[str] = "Old Name",
              source: str = SOURCE_BROWSER) -> str:
    return await reconnector.request(SID, name, previous_name=previous, source=source)


@pytest.mark.asyncio
async def test_two_accounts_disconnect_and_reconnect_under_the_new_name() -> None:
    pane = FakePane()
    book = rc.ReconnectBook()
    assert await ask(pane.reconnector(book)) == rc.STEP_DONE
    assert pane.typed == ["/remote-control", "/remote-control New Name"]
    assert [key for key, _seen in pane.keys] == [rc.KEY_UP, rc.KEY_UP, rc.KEY_ENTER]
    assert pane.keys[-1][1] == screen.MENU_DISCONNECT, "Enter went to anything but the disconnect row"
    assert pane.bridge == "cse_new1" and book.ledger[SID] == "New Name" and SID not in book.pending


@pytest.mark.asyncio
async def test_one_account_does_nothing() -> None:
    pane = FakePane(accounts=ACCOUNTS_SINGLE)
    assert await ask(pane.reconnector()) == rc.REQ_ONE_ACCOUNT
    assert pane.typed == [] and pane.keys == []


@pytest.mark.asyncio
async def test_unknown_accounts_does_nothing() -> None:
    pane = FakePane(accounts=ACCOUNTS_UNKNOWN)
    assert await ask(pane.reconnector()) == rc.REQ_ACCOUNTS_UNKNOWN
    assert pane.typed == [] and pane.keys == []


@pytest.mark.asyncio
async def test_remote_control_not_connected_types_nothing() -> None:
    pane = FakePane(bridge=None)
    assert await ask(pane.reconnector()) == rc.REQ_NOT_CONNECTED
    assert pane.typed == [] and pane.keys == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name,previous", [("Same", "Same"), (" Same ", "Same")])
async def test_same_name_does_nothing(name: str, previous: str) -> None:
    pane = FakePane()
    assert await ask(pane.reconnector(), name=name, previous=previous) == rc.REQ_SAME_NAME
    assert pane.typed == [] and pane.keys == []


@pytest.mark.asyncio
async def test_a_retry_of_the_name_already_reconnected_under_does_nothing() -> None:
    pane = FakePane()
    reconnector = pane.reconnector()
    assert await ask(reconnector, previous=None) == rc.STEP_DONE
    pane.typed.clear(), pane.keys.clear()
    assert await ask(reconnector, previous=None) == rc.REQ_SAME_NAME
    assert pane.typed == [] and pane.keys == []


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [SOURCE_BRANCH_KEPT, "something_else"])
async def test_non_owner_source_does_nothing(source: str) -> None:
    pane = FakePane()
    assert await ask(pane.reconnector(), source=source) == rc.REQ_NOT_OWNER
    assert pane.typed == [] and pane.keys == []


@pytest.mark.asyncio
async def test_the_retry_source_is_the_owners_rename() -> None:
    pane = FakePane()
    assert await ask(pane.reconnector(), source=SOURCE_RETRY) == rc.STEP_DONE


@pytest.mark.asyncio
async def test_a_draft_in_the_box_waits_then_runs_on_a_later_pass() -> None:
    pane = FakePane()
    pane.refusals = [LiveRenameNotReady("input_box_busy")]
    now = [1000.0]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING
    assert pane.typed == [] and pane.keys == [] and book.pending[SID].stage == rc.STAGE_START
    assert await reconnector.step(SID) == rc.STEP_NOT_DUE
    now[0] += rc.MIN_ATTEMPT_INTERVAL_SECONDS + 1
    assert await reconnector.step(SID) == rc.STEP_DONE
    assert pane.typed == ["/remote-control", "/remote-control New Name"]


@pytest.mark.asyncio
async def test_the_first_step_gives_up_quietly_when_the_box_never_clears() -> None:
    pane = FakePane()
    pane.refusals = [LiveRenameNotReady("input_box_busy")] * 3
    now = [1000.0]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING
    now[0] += rc.START_TTL_SECONDS + 1
    assert await reconnector.step(SID) == rc.STEP_EXPIRED
    assert SID not in book.pending and pane.keys == []


@pytest.mark.asyncio
async def test_an_unexpected_dialog_row_stops_without_enter_and_closes_the_dialog() -> None:
    pane = FakePane()
    pane.open_dialog_on_command = False
    pane.screen = PROMPT

    async def odd_command(session_id: str, text: str) -> None:
        pane.typed.append(text)
        pane.screen = dialog("continue").replace("❯ Continue", "❯ Something new")

    pane.type_command = odd_command  # type: ignore[method-assign]
    book = rc.ReconnectBook()
    assert await ask(pane.reconnector(book)) == rc.STEP_STOPPED
    assert [key for key, _seen in pane.keys] == [rc.KEY_ESCAPE]
    assert rc.KEY_ENTER not in [key for key, _seen in pane.keys] and SID not in book.pending


@pytest.mark.asyncio
async def test_no_dialog_after_the_command_presses_no_key() -> None:
    pane = FakePane()
    pane.open_dialog_on_command = False
    assert await ask(pane.reconnector()) == rc.STEP_STOPPED
    assert pane.keys == [] and pane.typed == ["/remote-control"]


@pytest.mark.asyncio
async def test_the_dialog_is_matched_without_regard_to_case() -> None:
    assert screen.classify_menu(dialog("continue").upper()) == screen.MENU_CONTINUE
    assert screen.classify_menu(dialog("disconnect").lower()) == screen.MENU_DISCONNECT


@pytest.mark.asyncio
async def test_a_key_is_refused_when_the_screen_changed_under_it() -> None:
    pane = FakePane()
    pane.screen = PROMPT
    assert await pane.press(SID, rc.KEY_ENTER, lambda cap: screen.classify_menu(cap) == screen.MENU_DISCONNECT) is False
    assert pane.keys == []


@pytest.mark.asyncio
async def test_disconnected_then_a_failed_connect_is_retried_until_it_lands() -> None:
    pane = FakePane()
    now = [1000.0]
    book = rc.ReconnectBook()
    original = pane.type_command
    calls = {"connect_refusals": 2}

    async def flaky(session_id: str, text: str) -> None:
        if text.startswith("/remote-control ") and calls["connect_refusals"]:
            calls["connect_refusals"] -= 1
            raise LiveRenameNotReady("input_box_busy")
        await original(session_id, text)

    pane.type_command = flaky  # type: ignore[method-assign]
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING
    assert pane.bridge is None and book.pending[SID].stage == rc.STAGE_CONNECT
    assert reconnector.wants_attempt(SID, state="busy") is False
    for _ in range(2):
        now[0] += rc.MIN_ATTEMPT_INTERVAL_SECONDS + 1
        assert reconnector.wants_attempt(SID, state="done_idle")
        await reconnector.step(SID)
    assert pane.bridge == "cse_new1" and book.ledger[SID] == "New Name" and SID not in book.pending
    assert [key for key, _seen in pane.keys].count(rc.KEY_ENTER) == 1, "the disconnect must not run twice"


@pytest.mark.asyncio
async def test_a_connect_that_never_lands_ends_in_an_error_after_the_ttl() -> None:
    pane = FakePane()
    now = [1000.0]
    book = rc.ReconnectBook()
    original = pane.type_command

    async def refuses_connect(session_id: str, text: str) -> None:
        if text.startswith("/remote-control "):
            raise LiveRenameNotReady("input_box_busy")
        await original(session_id, text)

    pane.type_command = refuses_connect  # type: ignore[method-assign]
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING
    now[0] += rc.PENDING_TTL_SECONDS + 1
    assert await reconnector.step(SID) == rc.STEP_EXPIRED and SID not in book.pending


@pytest.mark.asyncio
async def test_a_connect_the_pane_failed_to_take_is_retried_then_given_up_with_an_error() -> None:
    pane = FakePane()
    original = pane.type_command

    async def fails_connect(session_id: str, text: str) -> None:
        if text.startswith("/remote-control "):
            pane.typed.append(text)
            raise LiveRenameFailed("paste_failed")
        await original(session_id, text)

    pane.type_command = fails_connect  # type: ignore[method-assign]
    now = [1000.0]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING and book.pending[SID].stage == rc.STAGE_CONNECT
    with capture_logs() as logs:
        for _ in range(rc.MAX_CONNECT_ATTEMPTS):
            now[0] += rc.MIN_ATTEMPT_INTERVAL_SECONDS + 1
            last = await reconnector.step(SID)
    assert last == rc.STEP_STOPPED and SID not in book.pending
    assert pane.typed.count("/remote-control New Name") == rc.MAX_CONNECT_ATTEMPTS
    assert [log["event"] for log in logs if log["log_level"] == "error"] == ["rc_reconnect_left_disconnected"]


@pytest.mark.asyncio
async def test_a_newer_owner_name_replaces_the_one_waiting() -> None:
    pane = FakePane()
    pane.refusals = [LiveRenameNotReady("input_box_busy")]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book)
    assert await ask(reconnector, name="First") == rc.STEP_WAITING
    assert await ask(reconnector, name="Second", previous="First") == rc.REQ_UPDATED
    assert book.pending[SID].name == "Second"
