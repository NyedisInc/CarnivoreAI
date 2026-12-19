
from __future__ import annotations

import asyncio
from typing import List

import pytest

from src.core.session_delivery import input_lock as lock


@pytest.fixture(autouse=True)
def _clean_registry():
    lock._WINDOWS.clear()
    yield
    lock._WINDOWS.clear()


def test_without_a_send_every_key_passes():
    assert lock.admit("p", "abc") is lock.Admission.PASS
    assert lock.admit(None, "abc") is lock.Admission.PASS
    assert lock.abort_send("p", lock.REASON_INTERRUPT) is False


def test_ordinary_keys_are_held_and_flushed_in_arrival_order():
    window = lock.open_window("p")
    assert [lock.admit("p", k) for k in ("a", "\x1b[I", "b")] == [lock.Admission.HELD] * 3
    assert not window.aborted
    written: List[str] = []

    async def write(keys: str) -> None:
        written.append(keys)

    asyncio.run(lock.close_window(window, write))
    assert written == ["a", "\x1b[I", "b"] and "p" not in lock._WINDOWS


@pytest.mark.parametrize("key", ["\x1b", "\x03"])
def test_a_lone_esc_or_ctrl_c_aborts_and_is_held_after_the_rest(key):
    window = lock.open_window("p")
    lock.admit("p", "a")
    lock.admit("p", key)
    assert window.abort_reason == lock.REASON_KEY and [text for text, _ in window.held] == ["a", key]


@pytest.mark.parametrize("sequence", ["\x1b[I", "\x1b[O", "\x1b[A", "\x1bOP", "\x1ba"])
def test_a_sequence_that_starts_with_esc_never_aborts(sequence):
    window = lock.open_window("p")
    lock.admit("p", sequence)
    assert not window.aborted


def test_the_first_abort_reason_is_kept_and_abort_send_reports_a_running_send():
    window = lock.open_window("p")
    assert lock.abort_send("p", lock.REASON_DIALOG_ANSWER) is True
    lock.abort_send("p", lock.REASON_INTERRUPT)
    assert window.abort_reason == lock.REASON_DIALOG_ANSWER


def test_a_full_buffer_aborts_the_send():
    window = lock.open_window("p")
    lock.admit("p", "x" * (lock.MAX_HELD_BYTES + 1))
    assert window.abort_reason == lock.REASON_BUFFER_FULL


def test_keys_arriving_during_the_flush_join_it_in_order():
    window = lock.open_window("p")
    lock.admit("p", "1")
    written: List[str] = []

    async def write(keys: str) -> None:
        written.append(keys)
        if len(written) == 1:
            assert lock.admit("p", "2") is lock.Admission.HELD

    asyncio.run(lock.close_window(window, write))
    assert written == ["1", "2"]


def test_a_failed_flush_is_logged_not_raised_and_the_window_closes():
    window = lock.open_window("p")
    lock.admit("p", "1")

    async def write(keys: str) -> None:
        raise RuntimeError("tmux is gone")

    asyncio.run(lock.close_window(window, write))
    assert "p" not in lock._WINDOWS


def test_two_windows_on_one_pane_are_refused():
    lock.open_window("p")
    with pytest.raises(lock.SendWindowError):
        lock.open_window("p")


def test_the_keystroke_record_feeds_focus_and_the_debounce():
    lock.KEYSTROKES.note("p", now=100.0)
    assert lock.KEYSTROKES.names_within(120.0, now=150.0) == {"p"}
    assert lock.KEYSTROKES.names_within(120.0, now=300.0) == set()
    assert lock.KEYSTROKES.claim("ses_1", 1.0, now=10.0) is True
    assert lock.KEYSTROKES.claim("ses_1", 1.0, now=10.5) is False
    assert lock.KEYSTROKES.claim("ses_1", 1.0, now=11.5) is True


def test_session_demote_and_contacts_read_the_one_record():
    from src.core.pack.reserve import session_demote

    lock.KEYSTROKES.note("p", now=500.0)
    assert lock.KEYSTROKES.names_within(120.0, now=510.0) == {"p"}
    assert session_demote.focused_sessions(now=510.0) == {"p"}


def test_an_unnamed_pane_gets_no_window():
    with pytest.raises(lock.SendWindowError):
        lock.open_window("")


def test_a_full_buffer_keeps_nothing_more():
    window = lock.open_window("p")
    lock.admit("p", "x" * lock.MAX_HELD_BYTES)
    held_before = window.held_bytes
    lock.admit("p", "more")
    assert window.abort_reason == lock.REASON_BUFFER_FULL and window.held_bytes == held_before


def test_each_held_batch_goes_out_through_its_own_sender_in_order():
    window = lock.open_window("p")
    sent: List[str] = []

    async def sender(keys: str) -> None:
        sent.append("via-manager:" + keys)

    async def fallback(keys: str) -> None:
        sent.append("fallback:" + keys)

    lock.admit("p", "a", sender)
    lock.admit("p", "b")
    asyncio.run(lock.close_window(window, fallback))
    assert sent == ["via-manager:a", "fallback:b"]


def test_clear_empties_the_keystroke_record():
    lock.KEYSTROKES.note("p", now=1.0)
    lock.KEYSTROKES.claim("k", 5.0, now=1.0)
    lock.KEYSTROKES.clear()
    assert lock.KEYSTROKES.names_within(1000.0, now=2.0) == set() and lock.KEYSTROKES.claim("k", 5.0, now=2.0)


def test_abort_and_wait_returns_only_after_the_held_keys_were_flushed():
    pane: List[str] = []

    async def scenario() -> None:
        window = lock.open_window("p")

        async def sender(keys: str) -> None:
            pane.append(keys)

        lock.admit("p", "a", sender)

        async def the_send_stops() -> None:
            await asyncio.sleep(0.05)
            await lock.close_window(window, sender)

        stopper = asyncio.create_task(the_send_stops())
        assert await lock.abort_and_wait("p", lock.REASON_DIALOG_ANSWER) is True
        pane.append("ANSWER")
        await stopper

    asyncio.run(scenario())
    assert pane == ["a", "ANSWER"]


def test_abort_and_wait_gives_up_after_its_cap_and_with_no_send_returns_false():
    async def scenario() -> None:
        assert await lock.abort_and_wait("p", lock.REASON_INTERRUPT) is False
        lock.open_window("p")
        assert await lock.abort_and_wait("p", lock.REASON_INTERRUPT, timeout=0.05) is True

    asyncio.run(scenario())


def test_a_cancel_during_the_flush_still_writes_every_held_key_in_order():
    window = lock.open_window("p")
    for key in "abcd":
        lock.admit("p", key)
    written: List[str] = []

    async def write(keys: str) -> None:
        await asyncio.sleep(0.05)
        written.append(keys)

    async def go():
        task = asyncio.ensure_future(lock.close_window(window, write))
        await asyncio.sleep(0.07)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.4)

    asyncio.run(go())
    assert written == ["a", "b", "c", "d"] and "p" not in lock._WINDOWS and window.closed.is_set()


def test_a_flush_write_that_hangs_is_bounded_and_the_window_still_closes(monkeypatch):
    monkeypatch.setattr(lock, "FLUSH_STEP_SECONDS", 0.2, raising=False)
    window = lock.open_window("p")
    lock.admit("p", "a")
    lock.admit("p", "b")

    async def write(keys: str) -> None:
        await asyncio.sleep(30)

    async def go():
        return await asyncio.wait_for(lock.close_window(window, write), 3)

    assert asyncio.run(go()) is True and "p" not in lock._WINDOWS and window.closed.is_set()
