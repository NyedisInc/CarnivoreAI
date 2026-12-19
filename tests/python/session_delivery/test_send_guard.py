
from __future__ import annotations

import asyncio
from typing import List, Optional

import pytest

from src.core.session_delivery import input_box, input_lock
from src.core.session_delivery.send_guard import STATE_RETURNED_TO_BOX, STATE_UNCERTAIN, PasteStoppedError, SendGuard

RULE = "─" * 40
BODY = "hello"


class ScriptedBackend:

    tmux_session = "carnivore_g"

    def __init__(self, boxes: List[Optional[str]]) -> None:
        self.boxes = boxes

    async def _run_tmux(self, *args: str, check: bool = True):
        box = self.boxes.pop(0) if len(self.boxes) > 1 else self.boxes[0]
        if box is None:
            return 1, b"", b""
        return 0, f"status\n{RULE}\n❯ {box}\n{RULE}\nfooter".encode(), b""


@pytest.fixture(autouse=True)
def _clean_windows():
    input_lock._WINDOWS.clear()
    yield
    input_lock._WINDOWS.clear()


def _guard(boxes: List[Optional[str]], family: Optional[str]) -> SendGuard:
    return SendGuard(ScriptedBackend(boxes), input_lock.open_window("carnivore_g"), BODY, family)


def test_a_claude_pane_with_an_unreadable_box_presses_no_enter():
    guard = _guard([None], input_box.FAMILY_CLAUDE)
    with pytest.raises(PasteStoppedError) as stopped:
        asyncio.run(guard.before_enter())
    assert stopped.value.reason == input_lock.REASON_BOX_UNREAD and stopped.value.state == STATE_UNCERTAIN


def test_a_claude_pane_whose_box_equals_the_body_may_press():
    assert asyncio.run(_guard([BODY], input_box.FAMILY_CLAUDE).before_enter()) is True


def test_a_key_beside_the_body_stops_as_returned_to_box():
    with pytest.raises(PasteStoppedError) as stopped:
        asyncio.run(_guard([BODY + "X"], input_box.FAMILY_CLAUDE).before_enter())
    assert stopped.value.state == STATE_RETURNED_TO_BOX and stopped.value.reason == input_lock.REASON_TERMINAL_INPUT


@pytest.mark.parametrize("family", [input_box.FAMILY_CODEX, None])
def test_codex_and_undeclared_panes_are_not_compared_with_a_box(family):
    assert asyncio.run(_guard(["something else entirely"], family).before_enter()) is True
    input_lock._WINDOWS.clear()
    assert asyncio.run(_guard([None], family).before_enter()) is True


@pytest.mark.parametrize("family", [input_box.FAMILY_CLAUDE, input_box.FAMILY_CODEX, None])
def test_the_abort_flag_stops_every_family(family):
    guard = _guard([BODY], family)
    input_lock.abort_send("carnivore_g", input_lock.REASON_INTERRUPT)
    with pytest.raises(PasteStoppedError):
        asyncio.run(guard.before_enter())


def test_a_flush_of_any_held_key_makes_the_stop_uncertain():
    backend = ScriptedBackend([BODY])
    guard = SendGuard(backend, input_lock.open_window("carnivore_g"), BODY, input_box.FAMILY_CLAUDE)
    input_lock.admit("carnivore_g", "\x03")
    with pytest.raises(PasteStoppedError) as stopped:
        asyncio.run(guard.checkpoint())
    assert stopped.value.state == STATE_RETURNED_TO_BOX
    guard.settle_stop(stopped.value, flushed=True)
    assert stopped.value.state == STATE_UNCERTAIN and stopped.value.reason == input_lock.REASON_KEY


def test_nothing_flushed_keeps_the_provisional_state():
    guard = _guard([BODY], input_box.FAMILY_CLAUDE)
    input_lock.admit("carnivore_g", "\x1b")
    with pytest.raises(PasteStoppedError) as stopped:
        asyncio.run(guard.checkpoint())
    guard.settle_stop(stopped.value, flushed=False)
    assert stopped.value.state == STATE_RETURNED_TO_BOX


def test_a_held_esc_still_reads_the_box():
    guard = _guard([BODY], input_box.FAMILY_CLAUDE)
    input_lock.admit("carnivore_g", "\x1b")
    with pytest.raises(PasteStoppedError) as stopped:
        asyncio.run(guard.checkpoint())
    assert stopped.value.state == STATE_RETURNED_TO_BOX


class TallBackend:

    tmux_session = "carnivore_g"

    def __init__(self, tail: str) -> None:
        self.tail = tail

    async def _run_tmux(self, *args: str, check: bool = True):
        return 0, f"{self.tail}\n{RULE}\nfooter".encode(), b""


TALL_BODY = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi"


def test_a_key_typed_into_a_box_taller_than_the_pane_is_returned_to_box():
    guard = SendGuard(TallBackend("lambda mu nu xi omicron piX"), input_lock.open_window("carnivore_g"), TALL_BODY, input_box.FAMILY_CLAUDE)
    with pytest.raises(PasteStoppedError) as stopped:
        asyncio.run(guard.before_enter())
    assert stopped.value.state == STATE_RETURNED_TO_BOX and stopped.value.reason == input_lock.REASON_TERMINAL_INPUT


def test_an_abort_after_an_enter_with_an_empty_box_means_it_submitted():
    guard = _guard([""], input_box.FAMILY_CLAUDE)
    input_lock.abort_send("carnivore_g", input_lock.REASON_KEY)
    assert asyncio.run(guard.checkpoint_after_enter()) is True
    input_lock._WINDOWS.clear()
    guard = _guard([BODY], input_box.FAMILY_CLAUDE)
    input_lock.abort_send("carnivore_g", input_lock.REASON_KEY)
    with pytest.raises(PasteStoppedError):
        asyncio.run(guard.checkpoint_after_enter())


def test_an_abort_before_the_paste_pastes_nothing():
    from src.core import tmux_one_shot

    class Recorder(ScriptedBackend):
        pasted = False

        async def _write_via_paste_buffer(self, data: bytes, bracketed: bool = False) -> None:
            Recorder.pasted = True

    backend = Recorder([BODY])
    window = input_lock.open_window("carnivore_g")
    window.abort(input_lock.REASON_KEY)
    with pytest.raises(tmux_one_shot.PasteNotSettledError):
        asyncio.run(tmux_one_shot._paste_settle_submit(backend, BODY, b"before", window, SendGuard(backend, window, BODY, input_box.FAMILY_CLAUDE)))
    assert Recorder.pasted is False


def _interrupted_guard(box: str) -> SendGuard:
    guard = _guard([box], input_box.FAMILY_CLAUDE)
    guard._window.abort(input_lock.REASON_INTERRUPT)
    return guard


def test_settle_stop_after_an_interrupt_is_returned_to_box_only_when_nothing_was_flushed():
    for flushed, state in ((False, STATE_RETURNED_TO_BOX), (True, STATE_UNCERTAIN)):
        input_lock._WINDOWS.clear()
        guard = _interrupted_guard(BODY)
        with pytest.raises(PasteStoppedError) as stopped:
            asyncio.run(guard.before_enter())
        assert stopped.value.reason == input_lock.REASON_INTERRUPT and stopped.value.state == STATE_RETURNED_TO_BOX
        guard.settle_stop(stopped.value, flushed=flushed)
        assert stopped.value.state == state


def test_an_empty_box_after_an_earlier_enter_is_a_submit_even_when_an_abort_arrived():
    assert asyncio.run(_interrupted_guard("").before_enter(allow_empty=True)) is False


def test_an_empty_box_before_the_first_enter_with_an_abort_still_stops():
    guard = _interrupted_guard("")
    with pytest.raises(PasteStoppedError):
        asyncio.run(guard.before_enter(allow_empty=False))
