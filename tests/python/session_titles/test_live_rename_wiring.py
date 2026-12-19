
from __future__ import annotations

import asyncio
import itertools
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import pytest

from src.core.attention.evidence import STATE_BUSY, STATE_DONE_IDLE, STATE_UNKNOWN
from src.core.session_delivery.input_lock import KEYSTROKES
from src.core.session_one_shot_gate import OneShotRefused
from src.core.session_titles import live_rename as lr
from src.core.session_titles import live_rename_delivery as ld
from src.core.session_titles import live_rename_exit
from src.core.session_titles import live_rename_wiring as wiring
from src.core.sessions import guarded_paste

RULE = "─" * 40
EMPTY = "\n".join(["● out", RULE, "❯ ", RULE, "  ? for shortcuts"])
DRAFT = "\n".join(["● out", RULE, "❯ half a thought", RULE, "  ? for shortcuts"])
_NAMES = itertools.count()

_NO_WRAPPERS = SimpleNamespace(_wrappers_reader=lambda: [])


class _Registry:

    def __init__(self, *, family: Optional[str] = "claude", live: bool = True, known: bool = True) -> None:
        self.tmux_name = f"carnivore_lrtest_{next(_NAMES)}"
        record = SimpleNamespace(agent_type=family, tmux_session=self.tmux_name)
        self.sessions: Dict[str, Any] = {"ses_1": record} if known else {}
        self.backends: Dict[str, Any] = {"ses_1": object()} if known and live else {}

    def get_session(self, session_id: str) -> Optional[Any]:
        return self.sessions.get(session_id)

    def get_backend(self, session_id: str) -> Optional[Any]:
        return self.backends.get(session_id)


class _Paste:

    def __init__(self) -> None:
        self.sent: List[str] = []
        self.written: List[bytes] = []
        self.after_write: Optional[Callable[[], None]] = None
        self.refuse: Optional[str] = None

    async def check(self, app_state: Any, session_id: str, text: str, options: Any) -> guarded_paste.GatedBody:
        async def no_gate() -> None:
            pass

        record = app_state.services.registry.get_session(session_id)
        backend = SimpleNamespace(write=self._write)
        return guarded_paste.GatedBody(record, backend, SimpleNamespace(text=text), no_gate, None, None, None)

    async def _write(self, data: bytes) -> None:
        self.written.append(data)
        if self.after_write is not None:
            self.after_write()

    async def paste(self, gated: guarded_paste.GatedBody, session_id: str, take_back: Any = None) -> None:
        try:
            await gated.gate()
        except OneShotRefused as refusal:
            raise guarded_paste.PasteRefused(refusal.code, refusal.message, session_id) from refusal
        if self.refuse:
            if self.refuse == guarded_paste.RETURNED_TO_BOX and take_back is not None:
                await take_back()
            raise guarded_paste.PasteRefused(self.refuse, "refused", session_id)
        self.sent.append(gated.clean.text)


@pytest.fixture
def pane(monkeypatch):
    screen = {"text": EMPTY}
    paste = _Paste()

    async def capture_text(backend: Any) -> Optional[str]:
        return screen["text"]

    monkeypatch.setattr(wiring, "_capture_text", capture_text)
    monkeypatch.setattr(guarded_paste, "check_through_gates", paste.check)
    monkeypatch.setattr(guarded_paste, "paste_gated", paste.paste)
    return screen, paste


def _app(registry: _Registry) -> Any:
    return SimpleNamespace(services=SimpleNamespace(registry=registry, session_manager=_NO_WRAPPERS))


def _observation(state: str = STATE_DONE_IDLE, family: Optional[str] = "claude") -> Any:
    return SimpleNamespace(verdict=SimpleNamespace(state=state), stale=False,
                           evidence=SimpleNamespace(agent_family=family))


def _observe(app: Any, queue: lr.LiveRenameQueue, observation: Any) -> int:
    async def run() -> int:
        before = set(wiring._TASKS)
        wiring.on_observation(app, "ses_1", observation, queue=queue)
        scheduled = [task for task in wiring._TASKS if task not in before]
        await asyncio.gather(*scheduled)
        return len(scheduled)

    return asyncio.run(run())


def _queued(queue: lr.LiveRenameQueue, name: str = "Spike", fallen: Optional[List[str]] = None, **kw: Any) -> None:
    if fallen is None:
        queue.queue("ses_1", name, source=lr.SOURCE_BROWSER, **kw)
    else:
        queue.queue("ses_1", name, source=lr.SOURCE_BROWSER, fallback=lambda: fallen.append(name), **kw)



def test_recent_typing_in_the_pane_keeps_the_rename_pending(pane):
    screen, paste = pane
    registry, queue = _Registry(), lr.LiveRenameQueue()
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER)
    KEYSTROKES.note(registry.tmux_name)

    _observe(_app(registry), queue, _observation())

    assert paste.sent == []
    assert queue.pending_for("ses_1").name == "Spike"


def test_typing_inside_the_paste_lock_refuses_before_anything_is_written(pane):
    screen, paste = pane
    registry = _Registry()
    KEYSTROKES.note(registry.tmux_name)

    with pytest.raises(lr.LiveRenameNotReady) as refused:
        asyncio.run(wiring._send_for(_app(registry))("ses_1", "/rename Spike"))

    assert refused.value.code == wiring.OWNER_TYPING and paste.sent == []



@pytest.mark.parametrize("code,expected", [
    ("pane_dialog_open", "LiveRenameNotReady"),
    ("dialog_unreadable", "LiveRenameNotReady"),
    ("input_box_busy", "LiveRenameNotReady"),
    ("paste_not_settled", "LiveRenameNotReady"),
    ("budget_held", "LiveRenameNotReady"),
    ("pane_not_an_agent", "LiveRenameUnreachable"),
    ("lead_shell_escape", "LiveRenameUnreachable"),
    ("session_not_found", "LiveRenameUnreachable"),
    ("returned_to_box", "LiveRenameFailed"),
    ("body_has_escape", "LiveRenameFailed"),
    ("a_code_nobody_has_heard_of", "LiveRenameFailed"),
])
def test_only_the_pre_write_refusals_mean_retry(pane, code, expected):
    screen, paste = pane
    paste.refuse = code

    with pytest.raises(lr.LiveRenameError) as raised:
        asyncio.run(wiring._send_for(_app(_Registry()))("ses_1", "/rename Spike"))

    assert type(raised.value).__name__ == expected
    assert raised.value.code == code


def test_an_unreachable_pane_drops_the_live_rename_and_falls_back_to_the_push():
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen, now=1000.0)

    async def capture(session_id: str) -> str:
        return EMPTY

    async def send(session_id: str, text: str) -> None:
        raise lr.LiveRenameUnreachable("pane_not_an_agent")

    deliverer = ld.LiveRenameDeliverer(queue, capture, send)
    outcome = asyncio.run(deliverer.attempt("ses_1", state=STATE_DONE_IDLE, family="claude", now=1000.0))

    assert outcome == ld.OUTCOME_UNREACHABLE
    assert queue.pending_for("ses_1") is None and fallen == ["Spike"]



def test_an_unread_family_takes_the_registry_family(pane):
    screen, paste = pane
    queue = lr.LiveRenameQueue()
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER)

    _observe(_app(_Registry(family=None)), queue, _observation(family=None))

    assert paste.sent == ["/rename Spike"]
    assert queue.pending_for("ses_1") is None


def test_no_family_anywhere_drops_the_rename_and_pushes_without_scheduling(pane):
    screen, paste = pane
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen)

    scheduled = _observe(_app(_Registry(known=False)), queue, _observation(family=None))

    assert scheduled == 0 and paste.sent == []
    assert queue.pending_for("ses_1") is None and fallen == ["Spike"]



def test_an_expired_rename_on_an_asleep_session_falls_back_to_the_push(pane):
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen, now=1.0)

    _observe(_app(_Registry(live=False)), queue, _observation(state=STATE_BUSY))

    assert queue.pending_for("ses_1") is None and fallen == ["Spike"]


def test_a_failed_send_is_dropped_without_a_push_into_the_running_claude(pane):
    screen, paste = pane
    paste.refuse = "returned_to_box"
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen)

    _observe(_app(_Registry()), queue, _observation())

    assert queue.pending_for("ses_1") is None and fallen == []


def _returned(pane, monkeypatch, screen_text: str, *, typing: bool = False) -> List[bytes]:
    screen, paste = pane
    registry = _Registry()
    paste.after_write = lambda: screen.update(text=EMPTY)

    async def gate_then_change(gated: Any, session_id: str, take_back: Any = None) -> None:
        await gated.gate()
        screen["text"] = screen_text
        if typing:
            KEYSTROKES.note(registry.sessions["ses_1"].tmux_session)
        if take_back is not None:
            await take_back()
        raise guarded_paste.PasteRefused(guarded_paste.RETURNED_TO_BOX, "box changed", session_id)

    monkeypatch.setattr(guarded_paste, "paste_gated", gate_then_change)
    with pytest.raises(lr.LiveRenameFailed):
        asyncio.run(wiring._send_for(_app(registry))("ses_1", "/rename Spike"))
    return paste.written


def _box(text: str) -> str:
    return "\n".join(["● out", RULE, "❯\u00a0" + text, RULE, "  ? for shortcuts"])


def test_a_returned_rename_whose_text_is_still_alone_in_the_box_is_cleared_by_us(pane, monkeypatch):
    assert _returned(pane, monkeypatch, _box("/rename Spike")) == [b"\x15"]


def test_a_returned_rename_with_the_owners_text_beside_it_is_left_alone(pane, monkeypatch):
    assert _returned(pane, monkeypatch, _box("/rename Spike please fix the login")) == []


def test_a_returned_rename_is_left_alone_while_the_owner_is_typing(pane, monkeypatch):
    assert _returned(pane, monkeypatch, _box("/rename Spike"), typing=True) == []


def test_an_asleep_session_drops_the_rename_and_pushes(pane):
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen)

    _observe(_app(_Registry(live=False)), queue, _observation())

    assert queue.pending_for("ses_1") is None and fallen == ["Spike"]


def test_removing_a_session_pushes_its_pending_rename_and_forgets_it():
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen)
    queue.note_typed("ses_1", "Older")

    wiring.forget_session("ses_1", None, queue=queue)

    assert fallen == ["Spike"] and queue.pending_for("ses_1") is None
    assert not queue.is_echo("ses_1", "Older") and not queue.holds("ses_1")


def test_route_rename_binds_the_push_as_the_fallback():
    queue, pushed = lr.LiveRenameQueue(), []
    registry = _Registry()

    def push(session_id: str, tmux_name: str, label: str) -> str:
        pushed.append((session_id, tmux_name, label))
        return "sent"

    assert wiring.route_rename(registry, push, "ses_1", "cloude_x", "Spike", wrappers=[], queue=queue) == wiring.ROUTE_LIVE
    assert pushed == []
    queue.forget("ses_1", "session_removed", push=True)
    assert pushed == [("ses_1", "cloude_x", "Spike")]



def test_queueing_the_pending_name_again_changes_nothing():
    queue, reads = lr.LiveRenameQueue(), []

    async def capture(session_id: str) -> str:
        reads.append(session_id)
        return DRAFT

    async def send(session_id: str, text: str) -> None:
        raise AssertionError("never typed over a draft")

    deliverer = ld.LiveRenameDeliverer(queue, capture, send)
    first = queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)
    asyncio.run(deliverer.attempt("ses_1", state=STATE_DONE_IDLE, family="claude", now=1000.0))
    again = queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1001.0)
    outcome = asyncio.run(deliverer.attempt("ses_1", state=STATE_DONE_IDLE, family="claude", now=1002.0))

    assert again is first and outcome == ld.OUTCOME_NOT_DUE and len(reads) == 1


def test_queueing_the_in_flight_name_again_does_not_type_it_twice():
    queue, sent = lr.LiveRenameQueue(), []

    async def capture(session_id: str) -> str:
        return EMPTY

    async def send(session_id: str, text: str) -> None:
        queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.5)
        sent.append(text)

    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER, now=1000.0)
    deliverer = ld.LiveRenameDeliverer(queue, capture, send)
    asyncio.run(deliverer.attempt("ses_1", state=STATE_DONE_IDLE, family="claude", now=1000.0))

    assert sent == ["/rename Spike"] and queue.pending_for("ses_1") is None



def test_the_box_is_read_again_inside_the_lock(pane):
    screen, paste = pane
    screen["text"] = DRAFT

    with pytest.raises(lr.LiveRenameNotReady) as refused:
        asyncio.run(wiring._send_for(_app(_Registry()))("ses_1", "/rename Spike"))

    assert refused.value.code == guarded_paste.INPUT_BOX_BUSY and paste.sent == []


@pytest.mark.parametrize("state,expected", [(STATE_DONE_IDLE, 1), (STATE_BUSY, 0)])
def test_the_watcher_schedules_an_attempt_only_when_one_can_proceed(pane, state, expected):
    screen, paste = pane
    queue = lr.LiveRenameQueue()
    queue.queue("ses_1", "Spike", source=lr.SOURCE_BROWSER)

    assert _observe(_app(_Registry()), queue, _observation(state=state)) == expected
    assert (queue.pending_for("ses_1") is None) == bool(expected)


def _exited(monkeypatch, *, command: str = "zsh", dead: str = "0", under: Any = (), verdict: str = "absent",
            screen: Any = "$ ", pid: Any = 77) -> None:
    async def row(backend: Any, tmux_name: str) -> dict:
        return {"pane_current_command": command, "pane_dead": dead, "pid": pid, "pane_id": "%1", "created_at_epoch": 1}

    async def read_screen(backend: Any) -> Optional[str]:
        return screen

    monkeypatch.setattr(live_rename_exit, "_read_row", row)
    monkeypatch.setattr(live_rename_exit, "_read_screen", read_screen)
    monkeypatch.setattr(live_rename_exit, "_registry_verdict", lambda tmux_name: verdict)
    monkeypatch.setattr(live_rename_exit, "_processes_under", lambda pane_pid: None if under is None else list(under))
    monkeypatch.setattr(live_rename_exit, "_STRIKES", {})


def _unknown_passes(queue: lr.LiveRenameQueue, passes: int) -> None:
    for _ in range(passes):
        _observe(_app(_Registry()), queue, _observation(state=STATE_UNKNOWN))
        queue._last_attempt.clear()


def test_a_rename_of_a_session_whose_claude_quit_to_a_shell_is_pushed_at_once(pane, monkeypatch):
    _exited(monkeypatch)
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen)
    _unknown_passes(queue, live_rename_exit.STRIKES_NEEDED - 1)
    assert queue.pending_for("ses_1") is not None and fallen == [], "one or two reads must not decide"
    _unknown_passes(queue, 1)
    assert queue.pending_for("ses_1") is None and fallen == ["Spike"]


@pytest.mark.parametrize("kwargs", [
    {"command": "node"},
    {"under": ["/bin/zsh -c source w.zsh", "claude --resume x"]},
    {"under": ["node /x/cli.js"]},
    {"verdict": "ok"},
    {"verdict": "unreadable"},
    {"under": None},
    {"screen": None},
    {"screen": "Select login method:\n1. Claude account"},
    {"pid": None},
])
def test_a_claude_that_may_be_running_is_never_pushed_into(pane, monkeypatch, kwargs):
    _exited(monkeypatch, **kwargs)
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen)
    _unknown_passes(queue, live_rename_exit.STRIKES_NEEDED + 2)
    assert queue.pending_for("ses_1") is not None and fallen == []


def test_a_dead_pane_is_pushed_too(pane, monkeypatch):
    _exited(monkeypatch, command="zsh", dead="1")
    queue, fallen = lr.LiveRenameQueue(), []
    _queued(queue, fallen=fallen)
    _unknown_passes(queue, live_rename_exit.STRIKES_NEEDED)
    assert fallen == ["Spike"]


def test_nothing_pending_costs_nothing(pane):
    assert _observe(_app(_Registry()), lr.LiveRenameQueue(), _observation()) == 0


class _RealRecordRegistry:

    def __init__(self, agent_type):
        from src.models.sessions import Session

        self.record = Session(id="ses_real", working_dir="/tmp/p", agent_type=agent_type)

    def get_session(self, session_id):
        return self.record

    def get_backend(self, session_id):
        return object()


def test_live_family_reads_a_real_session_record_without_raising():
    assert wiring.live_family(_RealRecordRegistry("claude-skip-permissions"), "ses_real", []) == "claude"
    assert wiring.live_family(_RealRecordRegistry(None), "ses_real", []) == "claude"
    assert wiring.live_family(_RealRecordRegistry("codex"), "ses_real", []) == "codex"


def test_a_shell_wrapper_is_not_a_claude_so_no_rename_is_typed_into_it():
    from src.core.agent_wrappers import AgentWrapper

    shell = AgentWrapper(id="shell-default", family="shell", label="Shell", script="shell-default.zsh")
    assert wiring.live_family(_RealRecordRegistry("shell-default"), "ses_real", [shell]) == "shell"
    queue, pushed = lr.LiveRenameQueue(), []
    route = wiring.route_rename(_RealRecordRegistry("shell-default"), lambda *a: pushed.append(a) or "sent",
                                "ses_real", "cloude_x", "Spike", wrappers=[shell], queue=queue)
    assert route == "sent" and queue.pending_for("ses_real") is None
