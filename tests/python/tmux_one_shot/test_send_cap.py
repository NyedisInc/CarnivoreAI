import asyncio
import sys
import threading
import time
from typing import List

import pytest

from src.core import tmux_one_shot as t
from src.core.session_delivery import input_box, input_lock, send_cap
from src.core.session_delivery.send_guard import PasteStoppedError
from src.core.session_delivery.send_guard import STATE_UNCERTAIN
from tests.python.tmux_one_shot.test_one_shot_owner_typing import NarrowPane, _fast  # noqa: F401

CLAUDE = input_box.FAMILY_CLAUDE
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


class HungPane(NarrowPane):

    def __init__(self, hang_on: int, **kw):
        super().__init__(**kw)
        self.calls, self.hang_on, self.children = 0, hang_on, []
        self.keys: List[str] = []

    async def _run_tmux(self, *args, check=False, **kw):
        self.calls += 1
        if self.calls == self.hang_on:
            proc = await asyncio.create_subprocess_exec(*SLEEPER)
            self.children.append(proc)
            await proc.wait()
        return await super()._run_tmux(*args, check=check, **kw)

    async def write(self, data) -> None:
        self.keys.append(data if isinstance(data, str) else data.decode())

    def release(self) -> None:
        for proc in self.children:
            if proc.returncode is None:
                proc.kill()


async def _run(coro, limit: float = 8.0):
    return await asyncio.wait_for(coro, limit)


@pytest.fixture(autouse=True)
def _clean():
    input_lock._WINDOWS.clear()
    yield
    input_lock._WINDOWS.clear()


def test_a_hung_call_after_the_paste_is_cut_at_the_cap_keys_released_and_nothing_late_goes_out(monkeypatch):
    monkeypatch.setattr(send_cap, "SEND_WINDOW_CAP_SECONDS", 0.6, raising=False)
    pane = HungPane(hang_on=4)

    async def go():
        sender = asyncio.ensure_future(t.paste_and_submit(pane, "/rename Spike", family=CLAUDE))
        await asyncio.sleep(0.2)
        assert input_lock.admit(pane.tmux_session, "a", pane.write) is input_lock.Admission.HELD
        assert input_lock.admit(pane.tmux_session, "b", pane.write) is input_lock.Admission.HELD
        started = time.monotonic()
        with pytest.raises(PasteStoppedError) as stop:
            await _run(sender)
        elapsed = time.monotonic() - started
        pane.release()
        await asyncio.sleep(0.5)
        return stop.value, elapsed

    stop, elapsed = asyncio.run(go())
    assert stop.state == STATE_UNCERTAIN and stop.reason == input_lock.REASON_SEND_TIMEOUT
    assert "look at the session before sending it again" in str(stop) and "not confirmed as sent" in str(stop)
    assert elapsed < 1.5 and pane.keys == ["a", "b"] and input_lock._WINDOWS == {}
    assert pane.enters == 0 and pane.submitted == []


def test_a_hung_call_before_the_paste_says_nothing_was_pasted(monkeypatch):
    monkeypatch.setattr(send_cap, "SEND_WINDOW_CAP_SECONDS", 0.5, raising=False)
    pane = HungPane(hang_on=1)

    async def go():
        with pytest.raises(t.PasteNotSettledError):
            await _run(t.paste_and_submit(pane, "/rename Spike", family=CLAUDE))
        pane.release()
        await asyncio.sleep(0.3)

    asyncio.run(go())
    assert pane.pasted is False and pane.enters == 0


def test_a_hung_paste_command_is_uncertain_never_nothing_sent(monkeypatch):
    monkeypatch.setattr(send_cap, "SEND_WINDOW_CAP_SECONDS", 0.5, raising=False)
    pane = NarrowPane()
    gate = threading.Event()

    async def stuck_paste(data, bracketed=True):
        pane.box, pane.pasted = data.decode(), True
        await asyncio.to_thread(gate.wait, 10)

    pane._write_via_paste_buffer = stuck_paste

    async def go():
        try:
            with pytest.raises(PasteStoppedError) as stop:
                await _run(t.paste_and_submit(pane, "/rename Spike", family=CLAUDE))
        finally:
            gate.set()
        await asyncio.sleep(0.2)
        return stop.value

    assert asyncio.run(go()).state == STATE_UNCERTAIN and pane.enters == 0


def test_a_lone_ctrl_c_while_a_call_hangs_does_not_wait_for_the_cap():
    pane = HungPane(hang_on=4)

    async def go():
        sender = asyncio.ensure_future(t.paste_and_submit(pane, "/rename Spike", family=CLAUDE))
        await asyncio.sleep(0.3)
        input_lock.admit(pane.tmux_session, "\x03", pane.write)
        started = time.monotonic()
        with pytest.raises(PasteStoppedError):
            await _run(sender)
        elapsed = time.monotonic() - started
        pane.release()
        await asyncio.sleep(0.3)
        return elapsed

    elapsed = asyncio.run(go())
    assert elapsed < 3.0 and pane.keys == ["\x03"] and pane.enters == 0


def test_a_hung_transcript_lookup_is_bounded_and_the_send_goes_on(monkeypatch):
    monkeypatch.setattr(t, "TRANSCRIPT_LOOKUP_SECONDS", 0.3, raising=False)
    gate = threading.Event()
    monkeypatch.setattr(t._Delivery, "start", classmethod(lambda cls, backend, text: (gate.wait(10), cls(text[-80:], None))[1]))
    pane = NarrowPane()

    async def go():
        try:
            await _run(t.paste_and_submit(pane, "/rename Spike", family=CLAUDE), 5.0)
        finally:
            gate.set()

    asyncio.run(go())
    assert pane.submitted == ["/rename Spike"]


def test_the_cap_sits_above_the_legitimate_sum_of_the_step_limits():
    legit = 3.0 + 4.0 + 3 * 1.5 + 6.0
    assert legit == 17.5 and send_cap.SEND_WINDOW_CAP_SECONDS > legit + t.TRANSCRIPT_LOOKUP_SECONDS
