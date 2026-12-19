
from __future__ import annotations

import dataclasses
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional, Tuple

import pytest

from src.core.session_titles import remote_control_reconnect as rc
from src.core.session_titles import remote_control_screen as screen
from src.core.session_titles.live_rename import LiveRenameNotReady
from tests.python.session_titles.test_remote_control_reconnect import PROMPT, RULE, SID, FakePane, ask, dialog


def lagging(pane: FakePane, reads: int) -> None:
    state = {"left": reads}
    original = pane.read_bridge

    async def read_bridge(session_id: str) -> Tuple[bool, Optional[str]]:
        readable, bridge = await original(session_id)
        if bridge is None and any(key == rc.KEY_ENTER for key, _seen in pane.keys) and state["left"] > 0:
            state["left"] -= 1
            return True, "cse_old"
        return readable, bridge

    pane.read_bridge = read_bridge  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_a_slow_disconnect_stays_in_the_connect_stage_and_connects_when_the_registry_catches_up() -> None:
    pane = FakePane()
    lagging(pane, 30)
    now = [1000.0]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING
    assert book.pending[SID].stage == rc.STAGE_CONNECT and pane.typed == ["/remote-control"]
    for _ in range(40):
        now[0] += rc.MIN_ATTEMPT_INTERVAL_SECONDS + 1
        if await reconnector.step(SID) == rc.STEP_DONE:
            break
    assert pane.typed == ["/remote-control", "/remote-control New Name"] and book.ledger[SID] == "New Name"


@pytest.mark.asyncio
async def test_screen_text_is_never_evidence_that_it_disconnected() -> None:
    pane = FakePane()
    original = pane.press

    async def press(session_id: str, key: bytes, expect: Any) -> bool:
        if key == rc.KEY_ENTER and expect(pane.screen):
            pane.keys.append((key, "lost"))
            pane.screen = "Remote Control disconnected.\n" + PROMPT
            return True
        return await original(session_id, key, expect)

    pane.press = press  # type: ignore[method-assign]
    now = [1000.0]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING
    now[0] += rc.DISCONNECT_CONFIRM_SECONDS + rc.MIN_ATTEMPT_INTERVAL_SECONDS + 1
    assert await reconnector.step(SID) == rc.STEP_STOPPED
    assert pane.typed == ["/remote-control"] and pane.bridge == "cse_old", "typed a connect over a live connection"


def test_a_dialog_quoted_in_the_conversation_is_not_the_live_dialog() -> None:
    quoted = "\n".join(["● Here is the dialog:", "", "  Remote Control", "", "    Disconnect this session", "    Show QR code",
                        "  ❯ Continue", "", "  esc to close", RULE, "❯ ", RULE])
    assert screen.classify_menu(quoted) == screen.MENU_NONE and not screen.dialog_on_screen(quoted)
    assert screen.classify_menu(dialog("continue")) == screen.MENU_CONTINUE
    scrolled = dialog("continue") + "\n" + dialog("disconnect").replace("Remote Control", "x")
    assert screen.classify_menu(scrolled) != screen.MENU_NONE


@dataclasses.dataclass
class Disk:

    entries: Dict[str, Dict[str, Any]] = dataclasses.field(default_factory=dict)

    def write(self, entries: Dict[str, Dict[str, Any]]) -> None:
        self.entries = {sid: dict(entry) for sid, entry in entries.items()}

    def book(self) -> rc.ReconnectBook:
        return rc.ReconnectBook(read=lambda: self.entries, write=self.write)


def refuse_connects(pane: FakePane) -> None:
    original = pane.type_command

    async def refuses(session_id: str, text: str) -> None:
        if text.startswith("/remote-control "):
            raise LiveRenameNotReady("input_box_busy")
        await original(session_id, text)

    pane.type_command = refuses  # type: ignore[method-assign]


def with_pid(reconnector_pane: FakePane, book: rc.ReconnectBook, pid: Dict[str, Optional[int]], now: List[float]) -> rc.Reconnector:
    base = reconnector_pane.reconnector(book, clock=lambda: now[0])

    async def read_pid(session_id: str) -> Optional[int]:
        return pid["now"]

    return rc.Reconnector(dataclasses.replace(base._ports, pid=read_pid), book, clock=lambda: now[0])


@pytest.mark.asyncio
async def test_a_restart_between_the_disconnect_and_the_connect_still_reconnects() -> None:
    pane, disk, now, pid = FakePane(), Disk(), [1000.0], {"now": 4242}
    refuse_connects(pane)
    first = with_pid(pane, disk.book(), pid, now)
    assert await ask(first) == rc.STEP_WAITING
    assert disk.entries[SID]["name"] == "New Name" and disk.entries[SID]["pid"] == 4242 and disk.entries[SID]["old_bridge"] == "cse_old"

    pane2 = FakePane(bridge=None)
    reborn = disk.book()
    assert await reborn.restore(now[0] + 60) == 1
    restarted = with_pid(pane2, reborn, pid, now)
    now[0] += 120
    assert await restarted.step(SID) == rc.STEP_DONE
    assert pane2.typed == ["/remote-control New Name"] and disk.entries == {}, "the marker must go once it landed"


@pytest.mark.asyncio
async def test_a_claude_that_was_restarted_since_is_not_reconnected() -> None:
    disk, now = Disk(entries={SID: {"name": "New Name", "old_bridge": "cse_old", "pid": 4242, "queued_at": 1000.0}}), [1100.0]
    pane = FakePane(bridge=None)
    book = disk.book()
    await book.restore(now[0])
    reconnector = with_pid(pane, book, {"now": 9999}, now)
    assert await reconnector.step(SID) == rc.STEP_STOPPED
    assert pane.typed == [] and disk.entries == {}


@pytest.mark.asyncio
async def test_a_session_this_code_never_disconnected_has_no_entry_and_is_left_alone() -> None:
    pane, disk, now = FakePane(bridge=None), Disk(), [1000.0]
    book = disk.book()
    assert await book.restore(now[0]) == 0
    assert await with_pid(pane, book, {"now": 1}, now).step(SID) == rc.STEP_NONE and pane.typed == []


@pytest.mark.asyncio
async def test_a_second_rename_during_the_connect_is_typed_not_just_recorded() -> None:
    pane, now = FakePane(), [1000.0]
    book = rc.ReconnectBook()
    original = pane.type_command
    reconnector: rc.Reconnector

    async def renames_midway(session_id: str, text: str) -> None:
        await original(session_id, text)
        if text == "/remote-control New Name":
            assert await ask(reconnector, name="Newest", previous="New Name") == rc.REQ_UPDATED

    pane.type_command = renames_midway  # type: ignore[method-assign]
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_WAITING
    assert book.ledger[SID] == "New Name" and book.pending[SID].stage == rc.STAGE_START and book.pending[SID].name == "Newest"
    now[0] += rc.MIN_ATTEMPT_INTERVAL_SECONDS + 1
    assert await reconnector.step(SID) == rc.STEP_DONE
    assert pane.typed[-1] == "/remote-control Newest" and book.ledger[SID] == "Newest"


def holding(events: List[str]) -> Any:
    @asynccontextmanager
    async def hold(session_id: str) -> Any:
        events.append("hold")
        yield True
        events.append("release")

    return hold


@pytest.mark.asyncio
async def test_other_sends_are_held_from_before_the_first_command_until_the_menu_is_done() -> None:
    pane, events = FakePane(), []
    original, original_type = pane.press, pane.type_command

    async def press(session_id: str, key: bytes, expect: Any) -> bool:
        events.append("key")
        return await original(session_id, key, expect)

    async def type_command(session_id: str, text: str) -> None:
        events.append("type:" + text)
        await original_type(session_id, text)

    pane.type_command = type_command  # type: ignore[method-assign]
    base = pane.reconnector()
    reconnector = rc.Reconnector(dataclasses.replace(base._ports, hold=holding(events), press=press, type_command=type_command),
                                 rc.ReconnectBook())
    assert await ask(reconnector) == rc.STEP_DONE
    assert events[:2] == ["hold", "type:/remote-control"], "the hold must come first"
    assert events.index("release") > max(i for i, e in enumerate(events) if e == "key")
    assert events.index("release") < events.index("type:/remote-control New Name"), "the connect is typed after the release"
    assert events.count("hold") == 1 and events.count("release") == 1


@pytest.mark.asyncio
async def test_an_unavailable_hold_types_nothing_and_stays_pending() -> None:
    pane = FakePane()

    @asynccontextmanager
    async def never(session_id: str) -> Any:
        yield False

    base = pane.reconnector()
    book = rc.ReconnectBook()
    reconnector = rc.Reconnector(dataclasses.replace(base._ports, hold=never), book)
    assert await ask(reconnector) == rc.STEP_WAITING
    assert pane.typed == [] and pane.keys == [] and book.pending[SID].stage == rc.STAGE_START


@pytest.mark.asyncio
async def test_a_close_that_does_not_take_is_retried() -> None:
    pane = FakePane()
    pane.screen = dialog("continue")
    original, refused = pane.press, [1]

    async def press(session_id: str, key: bytes, expect: Any) -> bool:
        if key == rc.KEY_ESCAPE and refused:
            refused.pop()
            return False
        return await original(session_id, key, expect)

    pane.press = press  # type: ignore[method-assign]
    from src.core.session_titles import remote_control_dialog as dlg

    assert await dlg.close_dialog(pane.reconnector()._ports, SID) is True
    assert not screen.dialog_on_screen(pane.screen)


@pytest.mark.asyncio
async def test_a_dialog_that_shows_up_late_after_our_command_is_closed_inside_the_watch_window_only() -> None:
    pane, now = FakePane(), [1000.0]
    pane.open_dialog_on_command = False
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_STOPPED and SID in book.late_watch
    pane.screen = dialog("continue")
    assert await reconnector.sweep(SID) is True and not screen.dialog_on_screen(pane.screen)
    pane.screen = dialog("continue")
    now[0] += rc.LATE_DIALOG_WATCH_SECONDS + 1
    assert await reconnector.sweep(SID) is False and screen.dialog_on_screen(pane.screen)


@pytest.mark.asyncio
async def test_the_owners_own_menu_after_a_reconnect_is_left_alone() -> None:
    pane, now = FakePane(), [1000.0]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    assert await ask(reconnector) == rc.STEP_DONE
    assert SID not in book.late_watch
    pane.screen = dialog("continue")
    assert await reconnector.sweep(SID) is False and screen.dialog_on_screen(pane.screen)
    assert pane.keys[-1][0] != rc.KEY_ESCAPE


@pytest.mark.asyncio
async def test_a_sweep_never_runs_while_a_step_is_in_flight_and_a_new_run_clears_the_watch() -> None:
    pane, now = FakePane(), [1000.0]
    book = rc.ReconnectBook()
    reconnector = pane.reconnector(book, clock=lambda: now[0])
    book.late_watch[SID] = now[0] + 60
    book.pending[SID] = rc.PendingReconnect(SID, "X", rc.STAGE_START, now[0], "cse_old", in_flight=True)
    pane.screen = dialog("continue")
    assert await reconnector.sweep(SID) is False and pane.keys == []
    book.pending.clear()
    book.late_watch[SID] = now[0] + 60
    assert await ask(reconnector, name="Second", previous="Old") in (rc.STEP_DONE, rc.STEP_WAITING)
    assert SID not in book.late_watch or book.late_watch[SID] != now[0] + 60
