
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional, Tuple

import pytest

from src.core.attention import registry_index
from src.core.attention.registry_record import parse_registry_record
from src.core.session_titles import live_rename as lr
from src.core.session_titles import live_rename_delivery as ld
from src.core.session_titles import remote_control_reconnect as rc
from src.core.session_titles import remote_control_wiring as rcw
from src.core.session_titles import remote_control_screen as screen
from src.core.session_titles.transcript_accounts import ACCOUNTS_MULTIPLE, ACCOUNTS_UNKNOWN
from tests.python.session_titles.test_live_rename import EMPTY, _Pane
from tests.python.session_titles.test_remote_control_reconnect import PROMPT, dialog

TMUX = "carnivore_rctest"


def test_the_registry_record_carries_the_bridge_session_id() -> None:
    connected = parse_registry_record({"pid": 7, "status": "idle", "bridgeSessionId": "cse_abc"}, path_pid=None)
    disconnected = parse_registry_record({"pid": 7, "status": "idle", "bridgeSessionId": None}, path_pid=None)
    never = parse_registry_record({"pid": 7, "status": "idle"}, path_pid=None)
    assert (connected.bridge_session_id, disconnected.bridge_session_id, never.bridge_session_id) == ("cse_abc", None, None)


def test_a_rename_delivery_tells_the_hook_with_claudes_name_before_it() -> None:
    queue = lr.LiveRenameQueue()
    queue.note_claude_side("ses_1", "Old Name")
    queue.queue("ses_1", "New Name", source=lr.SOURCE_BROWSER)
    told: List[Tuple[str, Optional[str], str]] = []
    pane = _Pane(EMPTY)
    deliverer = ld.LiveRenameDeliverer(queue, pane.capture, pane.send,
                                       on_delivered=lambda pending, previous: told.append((pending.name, previous, pending.source)))
    outcome = asyncio.run(deliverer.attempt("ses_1", state="done_idle", family="claude", now=1000.0))
    assert outcome == ld.OUTCOME_DELIVERED and told == [("New Name", "Old Name", lr.SOURCE_BROWSER)]


def test_a_refused_rename_does_not_tell_the_hook() -> None:
    queue = lr.LiveRenameQueue()
    queue.queue("ses_1", "New Name", source=lr.SOURCE_BROWSER)
    told: List[Any] = []
    pane = _Pane(EMPTY)
    pane.refuse = "input_box_busy"
    deliverer = ld.LiveRenameDeliverer(queue, pane.capture, pane.send, on_delivered=lambda *args: told.append(args))
    asyncio.run(deliverer.attempt("ses_1", state="done_idle", family="claude", now=1000.0))
    assert told == []


class _Registry:

    def __init__(self) -> None:
        self.written: List[bytes] = []
        backend = SimpleNamespace(write=self._write)
        self.session = SimpleNamespace(tmux_session=TMUX, working_dir="/work")
        self.backend = backend

    async def _write(self, data: bytes) -> None:
        self.written.append(data)

    def get_session(self, session_id: str) -> Any:
        return self.session

    def get_backend(self, session_id: str) -> Any:
        return self.backend


def _ports(registry: _Registry, screen_text: List[str], *, typing: bool = False) -> rc.ReconnectPorts:
    async def capture(session_id: str) -> Optional[str]:
        return screen_text[0]

    async def send(session_id: str, text: str) -> None:
        pass
    return rcw.build_ports(registry, capture=capture, send=send, typed_recently=lambda session_id: typing)


def test_the_real_press_writes_a_key_only_on_the_expected_screen() -> None:
    registry, shown = _Registry(), [dialog("disconnect")]
    ports = _ports(registry, shown)
    is_disconnect = lambda cap: screen.classify_menu(cap) == screen.MENU_DISCONNECT
    assert asyncio.run(ports.press("ses_1", rc.KEY_ENTER, is_disconnect)) is True
    shown[0] = dialog("continue")
    assert asyncio.run(ports.press("ses_1", rc.KEY_ENTER, is_disconnect)) is False
    shown[0] = PROMPT
    assert asyncio.run(ports.press("ses_1", rc.KEY_ENTER, is_disconnect)) is False
    assert registry.written == [rc.KEY_ENTER]


def test_the_real_press_refuses_while_the_owner_is_typing() -> None:
    registry = _Registry()
    ports = _ports(registry, [dialog("disconnect")], typing=True)
    assert asyncio.run(ports.press("ses_1", rc.KEY_ENTER, screen.dialog_on_screen)) is False
    assert registry.written == []


def test_our_own_escape_closes_our_dialog_even_while_the_owner_types() -> None:
    registry = _Registry()
    ports = _ports(registry, [dialog("continue")], typing=True)
    assert asyncio.run(ports.press("ses_1", rc.KEY_ESCAPE, screen.dialog_on_screen)) is True
    assert registry.written == [rc.KEY_ESCAPE]
    shown = [PROMPT]
    assert asyncio.run(_ports(registry, shown, typing=True).press("ses_1", rc.KEY_ESCAPE, screen.dialog_on_screen)) is False
    assert registry.written == [rc.KEY_ESCAPE]


def test_the_hold_takes_the_pane_lock_and_our_own_keys_do_not_wait_on_it(monkeypatch) -> None:
    from src.core import tmux_one_shot
    from src.core.tmux_one_shot import pane_lock

    monkeypatch.setattr(tmux_one_shot, "_PASTE_LOCKS", {})

    async def run() -> List[str]:
        registry, order = _Registry(), []
        ports = _ports(registry, [dialog("disconnect")])

        async def other_send() -> None:
            async with pane_lock(TMUX):
                order.append("other")

        async with ports.hold("ses_1") as held:
            assert held is True
            waiting = asyncio.create_task(other_send())
            await asyncio.sleep(0.05)
            assert await ports.press("ses_1", rc.KEY_ENTER, screen.dialog_on_screen) is True
            order.append("walked")
        await waiting
        return order

    assert asyncio.run(run()) == ["walked", "other"]


def test_a_guarded_send_inside_the_hold_does_not_wait_on_the_lock_the_hold_took(monkeypatch) -> None:
    from src.core import tmux_one_shot

    monkeypatch.setattr(tmux_one_shot, "_PASTE_LOCKS", {})

    async def run() -> bool:
        ports = _ports(_Registry(), [PROMPT])
        async with ports.hold("ses_1") as held:
            assert held is True
            return tmux_one_shot._CALLER_HOLDS.get() == TMUX

    assert asyncio.run(run()) is True


def test_the_hold_gives_up_when_a_send_keeps_the_lock(monkeypatch) -> None:
    from src.core import tmux_one_shot
    from src.core.tmux_one_shot import pane_lock

    monkeypatch.setattr(tmux_one_shot, "_PASTE_LOCKS", {})
    monkeypatch.setattr(rcw, "HOLD_ACQUIRE_SECONDS", 0.05)

    async def run() -> bool:
        ports = _ports(_Registry(), [PROMPT])
        async with pane_lock(TMUX):
            async with ports.hold("ses_1") as held:
                return held

    assert asyncio.run(run()) is False


def test_the_real_pid_read_follows_the_pid_registry(monkeypatch) -> None:
    registry = _Registry()
    record = parse_registry_record({"pid": 7, "status": "idle", "bridgeSessionId": "cse_abc", "sessionId": "u-1"}, path_pid=None)
    monkeypatch.setattr(registry_index, "registry_for_session", lambda **kwargs: record)
    assert rcw.read_pid(registry, "ses_1") == 7
    monkeypatch.setattr(registry_index, "registry_for_session", lambda **kwargs: parse_registry_record({}, path_pid=None))
    assert rcw.read_pid(registry, "ses_1") is None


def test_the_real_bridge_read_follows_the_pid_registry(monkeypatch) -> None:
    registry = _Registry()
    record = parse_registry_record({"pid": 7, "status": "idle", "bridgeSessionId": "cse_abc", "sessionId": "u-1"}, path_pid=None)
    monkeypatch.setattr(registry_index, "registry_for_session", lambda **kwargs: record)
    assert rcw.read_bridge(registry, "ses_1") == (True, "cse_abc")
    monkeypatch.setattr(registry_index, "registry_for_session",
                        lambda **kwargs: parse_registry_record({"pid": 7, "status": "idle"}, path_pid=None))
    assert rcw.read_bridge(registry, "ses_1") == (True, None)
    monkeypatch.setattr(registry_index, "registry_for_session", lambda **kwargs: parse_registry_record({}, path_pid=None))
    assert rcw.read_bridge(registry, "ses_1") == (False, None)


def _write_transcript(path: Path, *records: dict) -> None:
    path.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records))


def test_the_real_accounts_read_follows_a_copy_to_its_origin(monkeypatch, tmp_path: Path) -> None:
    from src.core.bookmarks import locate

    _write_transcript(tmp_path / "origin.jsonl", {"type": "session-owner", "accountUuid": "acct-a"})
    _write_transcript(tmp_path / "copy.jsonl", {"type": "session-owner", "accountUuid": "acct-b"},
                      {"type": "attachment", "forkedFrom": {"sessionId": "origin"}})
    registry = _Registry()
    record = parse_registry_record({"pid": 7, "status": "idle", "sessionId": "copy"}, path_pid=None)
    monkeypatch.setattr(registry_index, "registry_for_session", lambda **kwargs: record)

    def find(conversation: str, working_dir: Optional[str], roots: Any = None) -> Path:
        found = tmp_path / f"{conversation}.jsonl"
        if not found.exists():
            raise locate.TranscriptUnavailable("absent")
        return found

    monkeypatch.setattr(locate, "find_transcript", find)
    assert rcw.read_accounts(registry, "ses_1") == ACCOUNTS_MULTIPLE
    (tmp_path / "origin.jsonl").rename(tmp_path / "moved.jsonl")
    assert rcw.read_accounts(registry, "ses_1") == ACCOUNTS_UNKNOWN


@pytest.mark.asyncio
async def test_the_delivery_hook_starts_the_reconnect_in_the_background() -> None:
    started: List[Any] = []
    seen: List[Tuple[str, str, Optional[str], str]] = []

    class _Reconnector:

        async def request(self, session_id: str, name: str, *, previous_name: Optional[str], source: str) -> str:
            seen.append((session_id, name, previous_name, source))
            return rc.STEP_DONE

    pending = lr.PendingLiveRename("ses_1", "New Name", 1.0, lr.SOURCE_BROWSER)
    tasks: List[asyncio.Task] = []

    def spawn(coro: Any) -> bool:
        started.append(coro)
        tasks.append(asyncio.get_running_loop().create_task(coro))
        return True

    rcw.schedule_after_delivery(_Reconnector(), spawn, pending, "Old Name")  # type: ignore[arg-type]
    assert seen == [] and len(started) == 1
    await asyncio.gather(*tasks)
    assert seen == [("ses_1", "New Name", "Old Name", lr.SOURCE_BROWSER)]
