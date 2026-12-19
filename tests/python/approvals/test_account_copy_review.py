
from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

import pytest

from src.config.provider_accounts import ProviderAccount
from src.core.account_switch import continue_ready, copy_owner, copy_prompt, launch_env, session_pin
from src.core.approvals import deliver
from src.core.approvals.auto_answer import account_copy, rules
from src.core.approvals.auto_answer import engine as engine_mod
from src.core.approvals.auto_answer.press import AckRefused, route_answer
from src.core.approvals.dialog_gate import CLEAR, OPEN, dialog_verdict
from src.core.approvals.extract import extract_dialog
from src.core.attention.evidence import STATE_BUSY
from src.core.session_startup_gate import GATE_AWAITING, GATE_READY, startup_screen_kind
from src.core.session_titles.remote_control_reconnect import RECONNECTS
from tests.python.approvals.auto_helpers import make_engine
from tests.python.approvals.test_account_copy import CONVERSATION, COPY_ROW, EMAIL, ROWS_OURS, drive
from tests.python.approvals.test_account_copy_raw import PROMPT_BOX, RAW1, RAW2, Pane, press_through_driver, with_history
from tests.python.approvals.test_auto_answer_rules import Presses, reading, screen

WORK = "work"
OTHER_CONVERSATION = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def _clean() -> Any:
    for reset in (copy_prompt.clear, RECONNECTS.pending.clear, deliver._LOCKS.clear):
        reset()
    yield
    for reset in (copy_prompt.clear, RECONNECTS.pending.clear, deliver._LOCKS.clear):
        reset()


def _info(label: str = "ZZ") -> Any:
    async def info(_sid: str) -> Any:
        return SimpleNamespace(session=SimpleNamespace(id=_sid, working_dir="/p"), agent_family="claude", startup_gate=GATE_AWAITING,
                               tmux_session="t", label=label)

    return info


async def _settle(engine: Any) -> None:
    for _ in range(40):
        pending = [t for t in engine._tasks if not t.done()]
        if not pending:
            return
        await asyncio.gather(*pending)



@pytest.mark.parametrize("settle", [0.03, 0.06, 0.1])
@pytest.mark.parametrize("round_", range(10))
def test_a_watcher_pass_that_reads_screen_two_inside_screen_ones_press_does_not_lose_it(settle: float, round_: int) -> None:
    screens = [screen(RAW1), screen(RAW2)]
    state = {"i": 0}
    pressed: List[str] = []
    box: dict = {}
    slow = _info()

    async def info(session_id: str) -> Any:
        await asyncio.sleep(0.003 * (round_ % 3))
        return await slow(session_id)

    class Manager:
        def tmux_socket_name(self) -> str:
            return "x"

        async def get_session_info(self, session_id: str) -> Any:
            return await info(session_id)

    class Watcher:

        async def tick_sessions(self, _ids: Any) -> int:
            return 0

        def observation_for(self, _sid: str) -> None:
            return None

    async def fake_driver(*, family: str, fingerprint: str, choice: Any, capture: Any, send: Any) -> Any:
        dialog = extract_dialog(screens[state["i"]], "claude")
        assert dialog.fingerprint == fingerprint
        pressed.append(choice.option)
        state["i"] += 1
        if state["i"] < 2:
            box["engine"].on_observation(SimpleNamespace(session_id="ses_1"), reading(extract_dialog(screens[1], "claude"), 9))
            await asyncio.sleep(settle)
        return dialog

    original = deliver.answer_dialog
    deliver.answer_dialog = fake_driver  # type: ignore[assignment]
    try:
        copy_prompt.note_launch("t", WORK)
        box["engine"] = make_engine(answer=route_answer(SimpleNamespace(attention_watcher=Watcher()), lambda: Manager()), info=info,
                                    rows=lambda: ROWS_OURS, account_email={WORK: EMAIL}.get)

        async def go() -> None:
            await box["engine"].on_observation(SimpleNamespace(session_id="ses_1"), reading(extract_dialog(screens[0], "claude"), 9))
            await _settle(box["engine"])

        asyncio.run(go())
    finally:
        deliver.answer_dialog = original  # type: ignore[assignment]
    assert pressed == [COPY_ROW, "Continue"]


def test_a_refused_screen_one_press_disarms_screen_two_and_a_retry_still_answers() -> None:
    copy_prompt.note_launch("t", WORK)
    calls: List[str] = []

    async def flaky(session_id: str, fingerprint: str, label: str, options: Any = None) -> None:
        calls.append(label)
        if len(calls) == 1:
            raise AckRefused("dialog_changed")

    engine = make_engine(answer=flaky, info=_info(), rows=lambda: ROWS_OURS, account_email={WORK: EMAIL}.get)

    async def go() -> None:
        dialog = extract_dialog(screen(RAW1), "claude")
        await engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(dialog, 9))
        assert copy_prompt.claim("t", 9).stage == copy_prompt.STAGE_NEW
        await engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(dialog, 9))

    asyncio.run(go())
    assert calls == [COPY_ROW, COPY_ROW] and copy_prompt.claim("t", 9).stage == copy_prompt.STAGE_FIRST



IDLE = "\n".join(["⏺ done", "", *PROMPT_BOX])


def _app() -> Any:
    async def get(session_id: str) -> Any:
        return SimpleNamespace(activity_status="idle", agent_family="claude", agent_type="claude", startup_gate=GATE_READY, tmux_session="t",
                               session=SimpleNamespace(id="s"), custom_profile=None)

    return SimpleNamespace(session_manager=SimpleNamespace(get_session_info=get))


def _capture(text: str) -> Any:
    async def read(_name: str) -> str:
        return text

    return read


@pytest.mark.parametrize("quote", [
    "⏺ The screen says This session belongs to another account, then asks.",
    "⏺ It asks Copy this session to me@example.com? twice.",
    "  ⎿ This session belongs to another account. Send a message to see your options.",
])
def test_words_quoted_in_an_idle_sessions_screen_never_read_as_a_dialog_open(quote: str) -> None:
    text = quote + "\n" + IDLE
    assert startup_screen_kind(text) is None
    assert asyncio.run(dialog_verdict(_app(), "s", capture=_capture(text))) == CLEAR
    assert continue_ready.shows_empty_prompt(text) is True


def test_the_real_captures_still_read_as_open() -> None:
    for name in (RAW1, RAW2, "account_copy_belongs.txt", "account_copy_confirm.txt"):
        assert asyncio.run(dialog_verdict(_app(), "s", capture=_capture(screen(name)))) == OPEN
    assert asyncio.run(dialog_verdict(_app(), "s", capture=_capture(with_history(screen(RAW1))))) == OPEN



def test_a_launch_seen_running_drops_its_note_so_a_later_in_app_resume_dialog_is_the_owners() -> None:
    copy_prompt.note_launch("t", WORK)
    engine = make_engine(answer=Presses(), rows=lambda: ROWS_OURS, account_email={WORK: EMAIL}.get)
    quiet = SimpleNamespace(stale=False, verdict=SimpleNamespace(state=STATE_BUSY), evidence=SimpleNamespace(dialog=None, identity=("s", "t", 1, 9)))
    assert engine.on_observation(SimpleNamespace(session_id="ses_1"), quiet) is None
    assert engine.on_observation(SimpleNamespace(session_id="ses_1"), quiet) is None
    assert copy_prompt.has_note("t") is False
    assert drive([screen(RAW1), screen(RAW2)], noted=False).labels == []


def test_a_pid_record_at_work_or_a_prompt_declines_and_a_note_tied_to_one_conversation_will_not_serve_another() -> None:
    assert drive([screen(RAW1)], launch_running=lambda _t: True).labels == []
    other = [SimpleNamespace(pid=9, ppid=1, command="zsh"), SimpleNamespace(pid=10, ppid=9, command=f"claude --resume {OTHER_CONVERSATION}")]
    copy_prompt.note_launch("t", WORK)
    assert copy_prompt.bind_resume("t", CONVERSATION) is True
    assert copy_prompt.bind_resume("t", OTHER_CONVERSATION) is False
    presses = Presses()
    engine = make_engine(answer=presses, info=_info(), rows=lambda: other, account_email={WORK: EMAIL}.get)

    async def go() -> None:
        await engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(extract_dialog(screen(RAW1), "claude"), 9))

    asyncio.run(go())
    assert presses.labels == []



def test_load_time_does_not_eat_the_short_clock_and_the_outer_limit_still_holds() -> None:
    for age in (170.0, 181.0, 600.0):
        copy_prompt.clear()
        copy_prompt.note_launch("t", WORK, now=copy_prompt.time.monotonic() - age)
        assert drive([screen(RAW1), screen(RAW2)], noted=False).labels == [COPY_ROW, "Continue"], age
    copy_prompt.clear()
    copy_prompt.note_launch("t", WORK, now=copy_prompt.time.monotonic() - 3600)
    assert drive([screen(RAW1)], noted=False).labels == []


def test_the_short_clock_runs_from_the_first_reading_of_the_dialog() -> None:
    copy_prompt.note_launch("t", WORK, now=0.0)
    assert copy_prompt.claim("t", 9, now=500.0) is not None
    assert copy_prompt.claim("t", 9, now=500.0 + copy_prompt.NOTE_SHORT_SECONDS - 1) is not None
    assert copy_prompt.claim("t", 9, now=500.0 + copy_prompt.NOTE_SHORT_SECONDS + 1) is None


def test_a_plain_restart_of_a_stuck_agent_is_answered_when_the_conversations_owner_is_another_account() -> None:
    copy_prompt.note_launch("t", WORK, moved=False)
    threads: List[int] = []

    def differs(account: str, conversation: str, folder: Optional[str]) -> Optional[bool]:
        threads.append(threading.get_ident())
        assert (account, conversation, folder) == (WORK, CONVERSATION, "/p")
        return True

    assert drive([screen(RAW1), screen(RAW2)], noted=False, owner_differs=differs).labels == [COPY_ROW, "Continue"]
    assert threads and threads[0] != threading.get_ident()
    for verdict in (False, None):
        copy_prompt.clear()
        copy_prompt.note_launch("t", WORK, moved=False)
        assert drive([screen(RAW1)], noted=False, owner_differs=lambda *_a, v=verdict: v).labels == []
    copy_prompt.clear()
    assert drive([screen(RAW1)], noted=False, owner_differs=lambda *_a: True).labels == []


def test_the_owner_read_is_bounded_to_the_tail_of_a_huge_transcript(tmp_path: Path) -> None:
    def owner(uuid: str) -> bytes:
        return (json.dumps({"type": "session-owner", "accountUuid": uuid}, separators=(",", ":")) + "\n").encode()

    filler = b'{"type":"user","message":"' + b"x" * (3 * 1024 * 1024) + b'"}\n'
    big = tmp_path / "c.jsonl"
    big.write_bytes(owner("old-owner") + filler + owner("new-owner") + b'{"type":"assistant"}\n')
    assert copy_owner.last_owner_uuid(big, tail_bytes=1024 * 1024) == "new-owner"
    only_old = tmp_path / "d.jsonl"
    only_old.write_bytes(owner("old-owner") + filler)
    assert copy_owner.last_owner_uuid(only_old, tail_bytes=1024 * 1024) is None
    assert copy_owner.last_owner_uuid(tmp_path / "missing.jsonl") is None



@pytest.mark.parametrize("quoted", ["dev_channels.txt", "trust_dialog.txt", "bypass_permissions_warning.txt", "mcp_server_approval.txt", "external_imports.txt"])
def test_a_quoted_other_startup_screen_above_does_not_hide_the_live_dialog(quoted: str) -> None:
    for live in (RAW1, RAW2):
        dialog = extract_dialog(screen(quoted) + "\n" + screen(live), "claude")
        assert dialog is not None and dialog.startup_kind == "account_copy", (quoted, live)
        assert account_copy.is_belongs_dialog(dialog) or account_copy.is_confirm_dialog(dialog)


def test_every_recorded_screen_decodes_exactly_as_it_did_before() -> None:
    snapshot = json.loads((Path(__file__).parent / "decode_snapshot_baseline.json").read_text())
    fixtures = Path(__file__).resolve().parents[2] / "fixtures"
    for name, expected in snapshot.items():
        path = next(fixtures.rglob(name))
        dialog = extract_dialog(path.read_text(), "claude")
        got = None if dialog is None else [dialog.startup_kind, dialog.kind, dialog.question, dialog.fingerprint[:16]]
        assert got == expected, name



@pytest.mark.parametrize("suffix", ["w40", "w55", "w80", "w80_longname"])
def test_narrow_panes_and_long_session_names_still_decode_and_press(suffix: str) -> None:
    one, two = screen(f"account_copy_belongs_{suffix}.txt"), screen(f"account_copy_confirm_{suffix}.txt")
    d1, d2 = extract_dialog(one, "claude"), extract_dialog(two, "claude")
    assert account_copy.is_belongs_dialog(d1) and account_copy.screen_email(d1) == EMAIL
    assert account_copy.is_confirm_dialog(d2) and account_copy.screen_email(d2) == EMAIL
    assert startup_screen_kind(one) == "account_copy" and startup_screen_kind(two) == "account_copy"
    assert press_through_driver([Pane(one), Pane(two)]) == [COPY_ROW, "Continue"]


def test_a_wrap_that_cuts_the_email_itself_is_never_answered() -> None:
    cut = len(EMAIL) // 2
    narrow = screen("account_copy_belongs_w40.txt")
    assert f"    {EMAIL} and\n" in narrow
    text = narrow.replace(f"    {EMAIL} and\n", f"    {EMAIL[:cut]}\n    {EMAIL[cut:]} and\n")
    dialog = extract_dialog(text, "claude")
    assert dialog is None or not account_copy.is_belongs_dialog(dialog) or account_copy.screen_email(dialog) != EMAIL
    assert drive([text]).labels == []



def test_an_extra_row_never_stops_the_answer_and_is_never_the_one_pressed() -> None:
    extra = screen(RAW1).replace(f"    {COPY_ROW}\n", f"    {COPY_ROW}\n    Continue, and don't ask again for this account\n")
    dialog = extract_dialog(extra, "claude")
    assert account_copy.is_belongs_dialog(dialog) and account_copy.copy_row_label(dialog) == COPY_ROW
    pane = Pane(extra)
    assert press_through_driver([pane]) == [COPY_ROW] and pane.keys == ["\x1b[B", "\x1b[B", "\r"]
    two_copy = screen(RAW1).replace("    Change login\n", f"    Change login\n    {COPY_ROW}\n")
    assert not account_copy.is_belongs_dialog(extract_dialog(two_copy, "claude"))


def test_a_copied_login_with_no_stored_email_keeps_the_owners_card(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = tmp_path / "relay"
    profile.mkdir()
    (profile / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True}))
    monkeypatch.setattr(launch_env, "_config_path", lambda: tmp_path / "config.json")
    monkeypatch.setattr(session_pin, "all_accounts", lambda _p: [ProviderAccount(id=WORK, name=WORK, provider="claude", claude_config_dir=str(profile))])
    assert copy_prompt.email_of_account(WORK) is None
    assert drive([screen(RAW1)], knows={WORK: copy_prompt.email_of_account(WORK)}).labels == []


def test_the_imported_session_restart_declares_its_resume() -> None:
    from src.api import imported_restart_routes

    assert "resuming_from" in inspect.getsource(imported_restart_routes._imported_restart)



def test_a_swarm_wake_does_not_post_a_card_for_a_screen_the_engine_is_about_to_answer() -> None:
    dialog = extract_dialog(screen(RAW1), "claude")
    info = SimpleNamespace(agent_family="claude", tmux_session="t", session=SimpleNamespace(id="ses_1", working_dir="/p"), startup_gate=GATE_AWAITING)
    assert asyncio.run(engine_mod.will_answer(dialog, info)) is False
    copy_prompt.note_launch("t", WORK)
    assert asyncio.run(engine_mod.will_answer(dialog, info)) is True



def test_a_raising_after_press_hook_is_logged_and_the_press_is_still_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(_ctx: Any) -> None:
        raise RuntimeError("hook broke")

    monkeypatch.setattr(rules, "RULES", tuple(dataclasses.replace(r, after_press=boom) if r.after_press is not None else r for r in rules.RULES))
    copy_prompt.note_launch("t", WORK)
    copy_prompt.advance("t", copy_prompt.STAGE_FIRST)
    recorded: List[str] = []
    presses = Presses()
    engine = make_engine(answer=presses, info=_info(), rows=lambda: ROWS_OURS, account_email={WORK: EMAIL}.get,
                         on_pressed=lambda _i, _d, _rule, label, _e: recorded.append(label))

    async def go() -> None:
        await engine.on_observation(SimpleNamespace(session_id="ses_1"), reading(extract_dialog(screen(RAW2), "claude"), 9))

    asyncio.run(go())
    assert presses.labels == ["Continue"] and recorded == ["Continue"]
