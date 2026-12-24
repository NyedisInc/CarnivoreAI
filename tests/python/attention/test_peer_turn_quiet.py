
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import pytest

from src.core.attention.agent_prompt import (
    clear_cache,
    is_agent_prompt_text,
    is_claude_peer_record,
    last_prompt_from_agent_agy,
    last_prompt_from_agent_claude,
    last_prompt_from_agent_codex,
)
from src.core.attention.display import to_display
from src.core.attention.evidence import (
    Evidence,
    FAMILY_CLAUDE,
    PaneVerdict,
)
from src.core.session_status import LIVENESS_LIVE
from src.core.attention.ledger import AttentionLedger
from src.core.attention.registry_record import REG_OK, RegistryRecord
from src.core.attention.transcript_facts import FACTS_FOUND, TranscriptFacts
from src.core.attention.watcher import AttentionWatcher, WatchTarget


def _t(offset_s: int = 0) -> datetime:
    return datetime(2026, 12, 22, 5, 30, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)




@pytest.mark.parametrize(
    "text",
    [
        'crosstalk from @Game (codex / o3) thread t-abc123 msg m-xyz789\nhello\nreply with crosstalk_reply(message_id="m-xyz789"). this is a peer agent, not the owner.',
        '<USER_REQUEST>\ncrosstalk from @AL.PH.A. (Home) (claude / opus) thread t-q6jv0 msg m-ROlo16\nbody\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: 2026-12-22.\n</ADDITIONAL_METADATA>',
        '<pasted_content id="1">\ncrosstalk from @Home (claude / sonnet) thread t-1 msg m-2\ncheck this\n</pasted_content>',
        'Another Claude session sent a message:\n<cross-session-message from="unknown" from-name="API-Budgets" from-mode="bypass">\ncrosstalk from @API-Budgets (custom / model unknown) thread t-3gP msg m-Kpv\nRound 2\n</cross-session-message>',
        'crosstalk from @SysOp (claude / opus) thread t-1 msg m-2\ndo task\nthis is your parent agent, not the owner.',
    ],
)
def test_is_agent_prompt_text_detects_all_harness_shapes(text: str) -> None:
    assert is_agent_prompt_text(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        "fix the bug in plan.ts",
        "<USER_REQUEST>\nCan you make it so that crosstalk doesn't trigger the comet?\n</USER_REQUEST>",
        "hey, I saw this line in logs:\ncrosstalk from @Game (codex / o3) thread t-1 msg m-2\nwhy did it happen?",
    ],
)
def test_is_agent_prompt_text_ignores_owner_messages(text: str) -> None:
    assert is_agent_prompt_text(text) is False


def test_is_claude_peer_record_covers_native_and_pasted() -> None:
    native = {
        "type": "user",
        "promptSource": "system",
        "turnOrigin": "peer",
        "origin": {"kind": "peer", "name": "Game"},
        "message": {"role": "user", "content": "Another Claude session sent a message:\ncrosstalk from @Game (codex / o3) thread t-1 msg m-2\nhi"},
    }
    pasted = {
        "type": "user",
        "promptSource": "typed",
        "turnOrigin": "human",
        "origin": {"kind": "human"},
        "message": {"role": "user", "content": "crosstalk from @Game (codex / o3) thread t-1 msg m-2\nhi"},
    }
    human = {
        "type": "user",
        "promptSource": "typed",
        "turnOrigin": "human",
        "origin": {"kind": "human"},
        "message": {"role": "user", "content": "please fix the sidebar"},
    }
    sidechain = {**native, "isSidechain": True}
    tool_res = {"type": "user", "toolUseResult": {"ok": True}, "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}}

    assert is_claude_peer_record(native) is True
    assert is_claude_peer_record(pasted) is True
    assert is_claude_peer_record(human) is False
    assert is_claude_peer_record(sidechain) is False
    assert is_claude_peer_record(tool_res) is False




def _write_jsonl(path: Path, rows: list[dict]) -> str:
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return str(path)


def test_claude_tail_reader_tracks_peer_to_human_and_back(tmp_path: Path) -> None:
    clear_cache()
    p = tmp_path / "claude.jsonl"
    _write_jsonl(p, [
        {"type": "user", "message": {"role": "user", "content": "hello from owner"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}},
        {"type": "user", "promptSource": "system", "turnOrigin": "peer", "origin": {"kind": "peer"},
         "message": {"role": "user", "content": "Another Claude session sent a message:\ncrosstalk from @A (claude / opus) thread t-1 msg m-1\nping"}},
        {"type": "user", "toolUseResult": {"x": 1}, "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u1"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "pong"}]}},
    ])
    assert last_prompt_from_agent_claude(str(p)) is True

    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": "now do X"}}) + "\n")
    assert last_prompt_from_agent_claude(str(p)) is False


def test_codex_tail_reader_tracks_peer_and_human(tmp_path: Path) -> None:
    clear_cache()
    p = tmp_path / "rollout.jsonl"
    _write_jsonl(p, [
        {"type": "event_msg", "payload": {"type": "user_message", "message": "owner prompt"}},
        {"type": "event_msg", "payload": {"type": "user_message", "message": "crosstalk from @Home (claude / opus) thread t-1 msg m-9\ncheck status"}},
        {"type": "event_msg", "payload": {"type": "task_complete"}},
    ])
    assert last_prompt_from_agent_codex(str(p)) is True

    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "thanks, next task"}}) + "\n")
    assert last_prompt_from_agent_codex(str(p)) is False


def test_agy_tail_reader_tracks_peer_and_human(tmp_path: Path) -> None:
    clear_cache()
    p = tmp_path / "transcript.jsonl"
    _write_jsonl(p, [
        {"type": "USER_INPUT", "content": "<USER_REQUEST>\nbuild widget\n</USER_REQUEST>"},
        {"type": "PLANNER_RESPONSE", "content": "done"},
        {"type": "USER_INPUT", "content": "<USER_REQUEST>\ncrosstalk from @Game (codex / o3) thread t-4X msg m-Sz\nhandoff\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nnow\n</ADDITIONAL_METADATA>"},
        {"type": "PLANNER_RESPONSE", "content": "acked"},
    ])
    assert last_prompt_from_agent_agy(str(p)) is True

    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>\nfix this next\n</USER_REQUEST>"}) + "\n")
    assert last_prompt_from_agent_agy(str(p)) is False




def _evidence(
    status: str,
    now: datetime,
    *,
    last_prompt_from_agent: Optional[bool],
    pane: Optional[PaneVerdict] = None,
    append_at: Optional[datetime] = None,
) -> Evidence:
    reg = RegistryRecord(
        verdict=REG_OK,
        pid=1234,
        status=status,
        waiting_for=None,
        status_updated_at=now,
        started_at=now - timedelta(minutes=5),
        session_uuid="conv-1",
        tmux_name="carnivore_a",
        cwd="/tmp",
        version=(2, 1, 283),
        detail="test",
    )
    facts = TranscriptFacts(
        verdict=FACTS_FOUND,
        pending_background_agents=0,
        pending_workflows=0,
        turn_end_at=append_at or (now if status == "idle" else now - timedelta(seconds=10)),
        newest_append_at=append_at or now,
    )
    return Evidence(
        tmux_liveness=LIVENESS_LIVE,
        agent_family=FAMILY_CLAUDE,
        registry=reg,
        transcript=facts,
        pane=pane or PaneVerdict(
            permission_dialog=False,
            question_dialog=False,
            trust_dialog=False,
            login_code=False,
        ),
        now=now,
        last_prompt_from_agent=last_prompt_from_agent,
    )


def test_watcher_suppresses_unread_on_peer_turn_and_restores_on_human_turn() -> None:
    target = WatchTarget(session_id="ses_1", key="carnivore_a@100")
    unread_calls: List[str] = []
    done_calls: List[str] = []
    toasts: List[str] = []
    sequence: List[Evidence] = [
        _evidence("idle", _t(0), last_prompt_from_agent=False),
        _evidence("busy", _t(5), last_prompt_from_agent=True),
        _evidence("idle", _t(10), last_prompt_from_agent=None, append_at=_t(10)),
        _evidence("idle", _t(15), last_prompt_from_agent=None, append_at=_t(10)),
        _evidence("busy", _t(20), last_prompt_from_agent=False),
        _evidence("idle", _t(25), last_prompt_from_agent=False, append_at=_t(25)),
        _evidence("idle", _t(30), last_prompt_from_agent=False, append_at=_t(25)),
    ]
    idx = {"i": 0}

    def read_evidence(_t_arg: WatchTarget, _now: datetime) -> Evidence:
        ev = sequence[idx["i"]]
        idx["i"] += 1
        return ev

    watcher = AttentionWatcher(
        list_targets=lambda: [target],
        read_evidence=read_evidence,
        raise_toast=lambda tgt, kind, _tr: toasts.append(f"{tgt.session_id}:{kind}"),
        set_unread=lambda tgt: unread_calls.append(tgt.session_id),
        on_busy_edge=lambda _tgt, _tr: None,
        on_done_edge=lambda tgt, _tr: done_calls.append(tgt.session_id),
        ledger=AttentionLedger(),
        now=lambda: _t(idx["i"] * 5),
    )

    async def run() -> None:
        await watcher.tick_once()
        await watcher.tick_once()
        assert watcher.is_peer_turn(target.key) is True
        await watcher.tick_once()
        await watcher.tick_once()
        assert unread_calls == []
        assert done_calls == ["ses_1"]
        obs = watcher.observation_for("ses_1")
        assert obs is not None
        assert to_display(obs.verdict, unread=False, tmux_status="idle") == "idle"
        await watcher.tick_once()
        assert watcher.is_peer_turn(target.key) is False
        await watcher.tick_once()
        await watcher.tick_once()
        assert unread_calls == ["ses_1"]
        assert done_calls == ["ses_1", "ses_1"]

    asyncio.run(run())


def test_watcher_still_alerts_on_blocking_dialog_during_peer_turn() -> None:
    target = WatchTarget(session_id="ses_2", key="carnivore_b@200")
    toasts: List[str] = []
    sequence: List[Evidence] = [
        _evidence("idle", _t(0), last_prompt_from_agent=True),
        _evidence(
            "waiting",
            _t(5),
            last_prompt_from_agent=True,
            pane=PaneVerdict(permission_dialog=True),
        ),
        _evidence(
            "waiting",
            _t(10),
            last_prompt_from_agent=True,
            pane=PaneVerdict(permission_dialog=True),
        ),
    ]
    idx = {"i": 0}

    def read_evidence(_t_arg: WatchTarget, _now: datetime) -> Evidence:
        ev = sequence[idx["i"]]
        idx["i"] += 1
        return ev

    watcher = AttentionWatcher(
        list_targets=lambda: [target],
        read_evidence=read_evidence,
        raise_toast=lambda tgt, kind, _tr: toasts.append(kind),
        set_unread=lambda _tgt: None,
        on_busy_edge=lambda _tgt, _tr: None,
        ledger=AttentionLedger(),
        now=lambda: _t(idx["i"] * 5),
    )

    async def run() -> None:
        await watcher.tick_once()
        await watcher.tick_once()
        await watcher.tick_once()

    asyncio.run(run())
    assert toasts == ["PermissionRequest"]
