
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, List, Optional

import pytest
from fastapi import WebSocketDisconnect

from src.api import ws_receive
from src.core.attention.evidence import STATE_BUSY, STATE_DONE_IDLE
from src.core.session_delivery.input_lock import KEYSTROKES
from src.core.session_delivery.send_guard import capture_pane, read_input_box
from src.core.session_startup_gate import GATE_READY
from src.core.session_one_shot_gate import PANE_DIALOG_OPEN, OneShotRefused
from src.core.session_titles import live_rename as lr
from src.core.session_titles import live_rename_wiring as wiring
from src.core.session_titles.live_rename_delivery import LiveRenameDeliverer
from src.core.sessions import guarded_paste

RULE = "─" * 40
TMUX = "carnivore_feed"


def _screen(box: Optional[str]) -> bytes:
    if box is None:
        return b"just some output\nno prompt here"
    return f"status line\n{RULE}\n❯ {box}\n{RULE}\nfooter".encode()


class _Backend:

    tmux_session = TMUX

    def __init__(self, screen: Optional[bytes]) -> None:
        self.screen, self.targets = screen, []  # type: Optional[bytes], List[str]

    async def _run_tmux(self, *args: str, check: bool = True):
        self.targets.append(args[args.index("-t") + 1])
        return (0, self.screen, b"") if self.screen is not None else (1, b"", b"")


class _Frames:

    def __init__(self, frames: List[bytes]) -> None:
        self.app, self.scope, self._frames = SimpleNamespace(), {}, [{"bytes": f} for f in frames]

    async def receive(self) -> dict:
        if self._frames:
            return self._frames.pop(0)
        raise WebSocketDisconnect()


class _Manager:

    def __init__(self) -> None:
        self.sent: List[str] = []

    def tmux_name_for(self, session_id: str) -> str:
        return TMUX

    async def send_input(self, text: str, session_id: Optional[str] = None) -> None:
        self.sent.append(text)


def _registry() -> Any:
    record = SimpleNamespace(tmux_session=TMUX, agent_type="claude")
    return SimpleNamespace(get_session=lambda sid: record, get_backend=lambda sid: object())


def _type_in_browser(frames: List[bytes]) -> _Manager:
    manager = _Manager()
    with pytest.raises(WebSocketDisconnect):
        asyncio.run(ws_receive.receive_messages(_Frames(frames), manager, session_id="ses_feed"))
    return manager



def test_a_key_typed_in_the_browser_holds_the_rename_back():
    registry = _registry()
    queue = lr.LiveRenameQueue()
    queue.queue("ses_feed", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)
    deliverer = LiveRenameDeliverer(queue, None, None, lambda sid: wiring.typed_recently(registry, sid))  # type: ignore[arg-type]
    assert deliverer.wants_attempt("ses_feed", state=STATE_DONE_IDLE, now=2000.0) is True

    assert _type_in_browser([b"a"]).sent == ["a"]

    assert wiring.typed_recently(registry, "ses_feed") is True
    assert deliverer.wants_attempt("ses_feed", state=STATE_DONE_IDLE, now=2000.0) is False


def test_the_strict_gate_inside_the_paste_lock_refuses_after_browser_typing(monkeypatch):
    async def gates(app_state: Any, session_id: str, text: str, options: Any) -> Any:
        async def fine() -> None:
            return None
        return guarded_paste.GatedBody(SimpleNamespace(tmux_session=TMUX), _Backend(_screen("")), SimpleNamespace(text=text),
                                       fine, None, None, None)

    pasted: List[str] = []

    async def paste(gated: Any, session_id: str, take_back: Any = None) -> None:
        try:
            await gated.gate()
        except OneShotRefused as refusal:
            raise guarded_paste.PasteRefused(refusal.code, refusal.message, session_id) from refusal
        pasted.append("pasted")

    monkeypatch.setattr(guarded_paste, "check_through_gates", gates)
    monkeypatch.setattr(guarded_paste, "paste_gated", paste)
    send = wiring._send_for(SimpleNamespace())

    asyncio.run(send("ses_feed", "/rename x"))
    assert pasted == ["pasted"]

    _type_in_browser([b"x"])
    with pytest.raises(lr.LiveRenameNotReady) as held:
        asyncio.run(send("ses_feed", "/rename x"))
    assert held.value.code == wiring.OWNER_TYPING and pasted == ["pasted"]


def test_the_demotion_clock_and_the_rename_check_are_one_record():
    from src.core.pack.reserve import session_demote

    _type_in_browser([b"a"])
    assert TMUX in session_demote.focused_sessions()
    assert session_demote.input_age(TMUX) == pytest.approx(KEYSTROKES.age(TMUX), abs=0.5)



@pytest.mark.parametrize("screen,expected", [(_screen(""), ""), (_screen("half a thought"), "half a thought"),
                                             (_screen(None), None), (None, None)])
def test_the_box_reader_distinguishes_empty_draft_no_box_and_unreadable(screen, expected):
    assert asyncio.run(read_input_box(_Backend(screen))) == expected


@pytest.mark.parametrize("screen,code", [(_screen("draft"), guarded_paste.INPUT_BOX_BUSY),
                                         (_screen(None), guarded_paste.INPUT_BOX_UNREAD),
                                         (None, guarded_paste.INPUT_BOX_UNREAD)])
def test_the_in_lock_empty_box_gate_refuses_a_draft_a_missing_box_and_an_unreadable_pane(screen, code):
    with pytest.raises(OneShotRefused) as refused:
        asyncio.run(guarded_paste._require_empty_box(_Backend(screen)))
    assert refused.value.code == code
    asyncio.run(guarded_paste._require_empty_box(_Backend(_screen(""))))


def _gate_world(monkeypatch, *, status: str, screen: bytes, verdict: str = "clear"):
    backend = _Backend(screen)
    session = SimpleNamespace(tmux_session=TMUX, agent_type="claude")
    info = SimpleNamespace(activity_status=status, startup_gate=GATE_READY, agent_type="claude", agent_family="claude", agent_family_source="wrapper", claude_session_uuid=None, label=None,
                           activity_hint=None, session=SimpleNamespace(tmux_created_epoch=1), session_row_id=1)

    async def get_info(session_id: str) -> Any:
        return info

    async def row(b: Any, name: Any) -> dict:
        return {"pane_current_command": "claude", "pane_dead": "0", "pid": 1, "pane_id": "%1"}

    async def proven(*a: Any, **k: Any) -> bool:
        return True

    async def dialog(app_state: Any, session_id: str, **k: Any) -> str:
        return verdict

    from src.core.approvals import dialog_gate
    monkeypatch.setattr(guarded_paste, "read_pane_row", row)
    monkeypatch.setattr(guarded_paste, "_foreground_agent_proven", proven)
    monkeypatch.setattr(dialog_gate, "dialog_verdict", dialog)
    app_state = SimpleNamespace(session_manager=SimpleNamespace(get_session_info=lambda session_id=None: get_info(session_id)))
    return app_state, session, backend


def _request(app_state: Any, session: Any, backend: Any, **options: Any) -> Any:
    return guarded_paste._GateRequest(app_state, "ses_feed", session, backend, guarded_paste.GateOptions(**options))



def test_the_idle_gate_is_fed_by_the_listing_status_and_the_watcher_state(monkeypatch):
    queue = lr.LiveRenameQueue()
    queue.queue("ses_feed", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)
    deliverer = LiveRenameDeliverer(queue, None, None)  # type: ignore[arg-type]
    assert deliverer.wants_attempt("ses_feed", state=STATE_BUSY, now=2000.0) is False

    opts = dict(idle_only=True, fresh_dialog_check=True, require_empty_input=True)
    app_state, session, backend = _gate_world(monkeypatch, status="working", screen=_screen(""))
    with pytest.raises(OneShotRefused) as busy:
        asyncio.run(guarded_paste._one_gate_pass(_request(app_state, session, backend, **opts), in_lock=True))
    assert busy.value.code == PANE_DIALOG_OPEN

    app_state, session, backend = _gate_world(monkeypatch, status="idle", screen=_screen(""))
    assert asyncio.run(guarded_paste._one_gate_pass(_request(app_state, session, backend, **opts), in_lock=True))[1] == "idle"


def test_the_empty_box_is_read_only_inside_the_lock(monkeypatch):
    app_state, session, backend = _gate_world(monkeypatch, status="idle", screen=_screen("a draft"))
    req = _request(app_state, session, backend, idle_only=True, require_empty_input=True)
    asyncio.run(guarded_paste._one_gate_pass(req))
    assert backend.targets == []
    with pytest.raises(OneShotRefused) as busy:
        asyncio.run(guarded_paste._one_gate_pass(req, in_lock=True))
    assert busy.value.code == guarded_paste.INPUT_BOX_BUSY


def test_a_caller_that_did_not_ask_for_an_empty_box_is_unchanged(monkeypatch):
    app_state, session, backend = _gate_world(monkeypatch, status="idle", screen=_screen("a draft"))
    asyncio.run(guarded_paste._one_gate_pass(_request(app_state, session, backend, idle_only=True), in_lock=True))
    assert backend.targets == []



def test_an_open_dialog_refuses_the_rename_paste(monkeypatch):
    app_state, session, backend = _gate_world(monkeypatch, status="idle", screen=_screen(""), verdict="open")
    with pytest.raises(OneShotRefused) as refused:
        asyncio.run(guarded_paste._one_gate_pass(_request(app_state, session, backend, idle_only=True, fresh_dialog_check=True)))
    assert refused.value.code == PANE_DIALOG_OPEN
    assert wiring.refusal_error(PANE_DIALOG_OPEN).__class__ is lr.LiveRenameNotReady



def test_the_pane_read_names_the_stored_tmux_session_exactly():
    backend = _Backend(_screen(""))
    asyncio.run(capture_pane(backend))
    assert backend.targets == [f"={TMUX}:"]


def test_the_wiring_reads_the_pane_of_the_session_it_was_asked_about():
    mine, other = _Backend(_screen("")), _Backend(_screen("other"))
    other.tmux_session = "carnivore_other"
    registry = SimpleNamespace(get_backend=lambda sid: {"ses_mine": mine, "ses_other": other}.get(sid))
    capture = wiring._capture_for(registry)  # type: ignore[arg-type]
    assert "❯" in str(asyncio.run(capture("ses_mine")))
    assert mine.targets == [f"={TMUX}:"] and other.targets == []
    assert asyncio.run(capture("ses_unknown")) is None
