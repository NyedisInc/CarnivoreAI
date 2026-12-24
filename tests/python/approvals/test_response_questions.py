
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import session_dialog_routes
from src.api.peer_auth import require_peer_sessions
from src.core import listing_attention
from src.core.approvals import response_questions
from src.core.attention.evidence import (
    FAMILY_CLAUDE,
    STATE_BUSY,
    STATE_DONE_IDLE,
    Evidence,
    EvidenceIdentity,
)
from src.core.attention.registry_record import REG_ABSENT, _empty_record
from src.core.attention.resolve import AttentionVerdict
from src.core.attention.transcript_facts import FACTS_UNREADABLE, TranscriptFacts
from src.core.attention.watcher import Observation, WatchTarget
from src.core.byoai.contracts import DecideResult, NotConfigured
from src.core.notifications import contracts
from src.core.notifications.sources import open_checks
from src.core.notifications.sources.approvals import ApprovalsSource
from src.core.session_status import LIVENESS_LIVE, STATUS_QUESTION, STATUS_WORKING
from src.core.sessions import guarded_paste


@pytest.fixture(autouse=True)
def _reset_store():
    response_questions.reset_store_for_tests()
    yield
    response_questions.reset_store_for_tests()


def _fake_observation(state: str = STATE_DONE_IDLE, *, dialog: Any = None, startup: Any = None) -> Observation:
    now = datetime.now(timezone.utc)
    ev = Evidence(
        tmux_liveness=LIVENESS_LIVE,
        agent_family=FAMILY_CLAUDE,
        identity=EvidenceIdentity(
            socket="default",
            tmux_name="carnivore_alpha",
            epoch=1700000000,
            pane_pid=42,
            conversation_uuid="conv-1",
        ),
        registry=_empty_record(REG_ABSENT, "test"),
        transcript=TranscriptFacts(verdict=FACTS_UNREADABLE),
        pane=None,
        now=now,
        dialog=dialog,
        startup_screen=startup,
    )
    verdict = AttentionVerdict(state=state, reason="done_idle" if state == STATE_DONE_IDLE else "busy", tier=1, detail="test")
    return Observation(verdict=verdict, evidence=ev, new_user_prompt_at=None, transcript_appended=False)


def _fake_info(session_id: str = "ses_1", name: str = "AlphaBot (Home)", tmux: str = "carnivore_alpha", family: str = FAMILY_CLAUDE):
    return SimpleNamespace(
        session=SimpleNamespace(id=session_id, name=name, tmux_session=tmux, working_dir="/tmp/repo", project_id=None),
        label=name,
        tmux_session=tmux,
        agent_family=family,
        project_name="Home",
    )


def test_read_last_claude_response_extracts_final_assistant_text_and_redacts(tmp_path: Path):
    jsonl = tmp_path / "conv-1.jsonl"
    rows = [
        {"type": "user", "message": {"role": "user", "content": "older prompt"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "older reply"}]}},
        {"type": "user", "message": {"role": "user", "content": "check status"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "internal"},
            {"type": "text", "text": "1. Say yes or no to the NAS writes.\n2. Say \"go\" once done."},
        ]}},
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = response_questions._last_claude_assistant_text(jsonl)
    assert out == '1. Say yes or no to the NAS writes.\n2. Say "go" once done.'


def test_read_last_codex_response_extracts_agent_message(tmp_path: Path):
    rollout = tmp_path / "rollout.jsonl"
    rows = [
        {"type": "event_msg", "payload": {"type": "agent_message", "message": "First update"}},
        {"type": "event_msg", "payload": {"type": "agent_message", "message": "Should I push to staging or production?"}},
    ]
    rollout.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = response_questions._last_codex_assistant_text(rollout)
    assert out == "Should I push to staging or production?"


def test_read_last_response_sync_redacts_secrets_and_falls_back_to_pane(monkeypatch):
    from src.core.attention_reader import AttentionEvidenceReader

    info = _fake_info(family="custom")
    manager = SimpleNamespace(tmux_socket_name=lambda: "default")
    watcher = SimpleNamespace(_reader=None)
    synthetic_tok = "ghp_" + "a1B2" * 9
    monkeypatch.setattr(
        AttentionEvidenceReader,
        "_capture",
        staticmethod(lambda _sock, _tmux, _lines: f"Please confirm token {synthetic_tok} before I deploy.\n✻ Cooked for 14s · done 12:03 PM\n❯ "),
    )
    text = response_questions.read_last_response_sync(info, watcher, manager)
    assert text is not None
    assert synthetic_tok not in text
    assert "[redacted]" in text
    assert "Cooked for 14s" not in text
    assert "before I deploy" in text


@pytest.mark.asyncio
async def test_classify_response_gates_on_confidence_and_fails_quiet():
    async def decide_yes(_feature_id: str, *, state: str, questions: dict):
        assert "NAS writes" in state
        return DecideResult(
            answers={
                "waiting_on_human": {"value": True, "probabilities": {"true": 0.91, "false": 0.09}},
                "kind": {"value": "decision"},
            },
        )

    res = await response_questions.classify_response("1. Say yes or no to the NAS writes.", decide_fn=decide_yes)
    assert res is not None and res.waiting is True and res.kind == "decision" and res.confidence == pytest.approx(0.91)

    async def decide_low_conf(_feature_id: str, **_kw):
        return DecideResult(
            answers={
                "waiting_on_human": {"value": True, "probabilities": {"true": 0.41, "false": 0.59}},
                "kind": {"value": "question"},
            },
        )

    low = await response_questions.classify_response("Let me know if you need anything else.", decide_fn=decide_low_conf)
    assert low is not None and low.waiting is False

    async def decide_jev_low(_feature_id: str, **_kw):
        return DecideResult(
            answers={
                "waiting_on_human": {"value": True, "probability": 0.58},
                "kind": {"value": "decision", "probabilities": {"decision": 0.9, "none": 0.1}},
            },
        )

    jev_low = await response_questions.classify_response("Standing by for Fable's verdict.", decide_fn=decide_jev_low)
    assert jev_low is not None and jev_low.waiting is False and jev_low.confidence == pytest.approx(0.58)

    async def decide_borderline_manual(_feature_id: str, **_kw):
        return DecideResult(
            answers={
                "waiting_on_human": {"value": True, "probability": 0.84},
                "kind": {"value": "manual_action", "probabilities": {"manual_action": 0.72, "none": 0.28}},
            },
        )

    borderline_manual = await response_questions.classify_response(
        "BOOM — YOU'RE IN. Close Google Cloud Console and go add your accounts. Let me know if anything gives you static.",
        decide_fn=decide_borderline_manual,
    )
    assert borderline_manual is not None and borderline_manual.waiting is False and borderline_manual.confidence == pytest.approx(0.84)

    async def decide_borderline_decision(_feature_id: str, **_kw):
        return DecideResult(
            answers={
                "waiting_on_human": {"value": True, "probability": 0.75},
                "kind": {"value": "decision"},
            },
        )

    borderline_dec = await response_questions.classify_response("Ready when you are.", decide_fn=decide_borderline_decision)
    assert borderline_dec is not None and borderline_dec.waiting is False and borderline_dec.confidence == pytest.approx(0.75)

    async def decide_jev_high(_feature_id: str, **_kw):
        return DecideResult(
            answers={
                "waiting_on_human": {"value": True, "probability": 0.93},
                "kind": {"value": "decision", "probabilities": {"decision": 0.98, "none": 0.02}},
            },
        )

    jev_high = await response_questions.classify_response("Which option do you want me to run?", decide_fn=decide_jev_high)
    assert jev_high is not None and jev_high.waiting is True and jev_high.confidence == pytest.approx(0.93)

    async def decide_not_configured(_feature_id: str, **_kw):
        raise NotConfigured("no decide connection")

    assert await response_questions.classify_response("Which branch should I deploy?", decide_fn=decide_not_configured) is None


def test_last_pane_response_text_strips_agy_tool_chrome_and_status_bar():
    pane = "\n".join([
        "  JUDGMENT CALL TO PASS UP TO THE OWNER: old crosstalk message",
        "○ Thought for 41.1s (Ground-truth file paths verified...)",
        "● Called 2 MCP tools (carnivore_carnivore/session_status, carnivore_carnivore/crosstalk_inbox)",
        "● Ran 7 commands (1 failed)",
        "● Called 1 MCP tool (carnivore_carnivore/crosstalk_reply) (ctrl+o to expand)",
        "",
        "  Export 13 (012345678) is live on https://demo.example.test:18443.",
        "",
        "  Standing by for Fable's verdict — zero deploys or repo changes while it runs.",
        "",
        "──────────────────────────────────────────────────────────────────────────────",
        ">",
        "──────────────────────────────────────────────────────────────────────────────",
        "auto · Gemini 4 Neon (High) · ▓▓▓▓░░░░░░ 43% · quota 71%",
    ])
    out = response_questions._last_pane_response_text(pane)
    assert out is not None
    assert "Export 13 (012345678) is live" in out
    assert "Standing by for Fable's verdict" in out
    assert "Called 1 MCP tool" not in out
    assert "ctrl+o to expand" not in out
    assert "Gemini 4 Neon" not in out
    assert "JUDGMENT CALL" not in out
    prompt_text = response_questions.DECIDE_QUESTIONS["waiting_on_human"]["question"]
    assert "another AI agent" in prompt_text and "peer session" in prompt_text


@pytest.mark.asyncio
async def test_store_lifecycle_provider_status_light_and_notification():
    store = response_questions.get_store()
    changed: List[str] = []
    store.subscribe(changed.append)

    info = _fake_info()
    manager = SimpleNamespace(
        get_session_info=AsyncMock(return_value=info),
        tmux_socket_name=lambda: "default",
        _registry=SimpleNamespace(sessions={"ses_1": info.session}),
        _label_for_tmux_name=lambda _n: "AlphaBot (Home)",
    )
    watcher = SimpleNamespace(_reader=None, observation_for=lambda _sid: _fake_observation(STATE_DONE_IDLE))
    target = WatchTarget(session_id="ses_1", key="carnivore_alpha@1", generation=(1, 0))

    async def fake_classify(text: str):
        return response_questions.Classification(waiting=True, kind="decision", confidence=0.95)

    store._classify_fn = fake_classify
    with patch.object(response_questions, "read_last_response_sync", return_value="1. Say yes or no to NAS writes.\n2. Say go."):
        store.on_done_edge(manager, watcher, target, _fake_observation(STATE_DONE_IDLE))
        await asyncio.gather(*list(store._tasks.values()))

    assert store.is_waiting("ses_1") is True
    assert changed == ["ses_1"]
    rq = store.get("ses_1")
    assert rq is not None and rq.kind == "decision"

    provider = response_questions.ResponseQuestionProvider(store, lambda: manager)
    items = await provider.items()
    assert len(items) == 1
    assert items[0]["source"] == "response_question"
    assert items[0]["id"] == rq.id
    assert items[0]["fingerprint"] == rq.fingerprint
    assert items[0]["session_name"] == "AlphaBot (Home)"

    now = datetime.now(timezone.utc)
    st_idle, _, _, _ = listing_attention.row_status_for_listing(
        _fake_observation(STATE_DONE_IDLE), unread=False, tmux_status="running", now=now, restart_floor=lambda: None, session_id="ses_1"
    )
    st_unread, _, _, _ = listing_attention.row_status_for_listing(
        _fake_observation(STATE_DONE_IDLE), unread=True, tmux_status="running", now=now, restart_floor=lambda: None, session_id="ses_1"
    )
    st_busy, _, _, _ = listing_attention.row_status_for_listing(
        _fake_observation(STATE_BUSY), unread=False, tmux_status="running", now=now, restart_floor=lambda: None, session_id="ses_1"
    )
    assert st_idle == STATUS_QUESTION
    assert st_unread == STATUS_QUESTION
    assert st_busy == STATUS_WORKING

    emitted: List[contracts.NotifyEvent] = []
    source = ApprovalsSource(lambda: watcher, lambda: manager, lambda: SimpleNamespace(list=lambda: []), get_response_questions=lambda: store)
    with patch.object(contracts, "emit", side_effect=emitted.append):
        source.on_gain([("response_question", rq.id)])
    assert len(emitted) == 1
    assert emitted[0].type_id == "session.question"
    assert emitted[0].instance_key == rq.id
    assert emitted[0].card_hint == {"ask": rq.question}
    assert open_checks.session_still_waiting(watcher, emitted[0]) is True

    store.clear("ses_1", dismiss=True, fingerprint=rq.fingerprint)
    assert store.is_waiting("ses_1") is False
    assert open_checks.session_still_waiting(watcher, emitted[0]) is False
    store._classify_fn = AsyncMock(side_effect=AssertionError("should not reclassify dismissed turn"))
    with patch.object(response_questions, "read_last_response_sync", return_value="1. Say yes or no to NAS writes.\n2. Say go."):
        store.on_done_edge(manager, watcher, target, _fake_observation(STATE_DONE_IDLE))
        await asyncio.gather(*list(store._tasks.values()))
    assert store.is_waiting("ses_1") is False

    rq2 = response_questions.ResponseQuestion(
        id=response_questions.response_item_id("ses_1", "f" * 64),
        session_id="ses_1",
        fingerprint="f" * 64,
        kind="question",
        question="Next question?",
        body="Next question?",
        created_at=rq.created_at,
    )
    assert store.set(rq2) is True
    assert store.is_waiting("ses_1") is True
    store.on_busy("ses_1")
    assert store.is_waiting("ses_1") is False


def test_reply_and_dismiss_routes_deliver_and_enforce_fingerprint():
    app = FastAPI()
    app.include_router(session_dialog_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_peer_sessions] = lambda: None
    info = _fake_info()
    app.state.session_manager = SimpleNamespace(
        get_session_info=AsyncMock(return_value=info),
        is_remote_session_id=lambda _sid: False,
    )
    store = response_questions.get_store()
    fp = "a" * 64
    rq = response_questions.ResponseQuestion(
        id=response_questions.response_item_id("ses_1", fp),
        session_id="ses_1",
        fingerprint=fp,
        kind="decision",
        question="Approve NAS writes?",
        body="1. Approve NAS writes?",
        created_at="2026-12-16T12:00:00+00:00",
        family=FAMILY_CLAUDE,
        confidence=0.93,
    )
    store.set(rq)

    client = TestClient(app)

    bad = client.post("/api/v1/sessions/ses_1/response-question/reply", json={"fingerprint": "b" * 64, "text": "yes"})
    assert bad.status_code == 409
    assert bad.json()["detail"]["reason"] == "stale"

    with patch.object(guarded_paste, "paste_through_gates", AsyncMock(side_effect=guarded_paste.PasteRefused("pane_dialog_open", "busy", "ses_1"))):
        refused = client.post("/api/v1/sessions/ses_1/response-question/reply", json={"fingerprint": fp, "text": "yes, go ahead"})
    assert refused.status_code == 409
    assert refused.json()["detail"]["reason"] == "pane_dialog_open"
    assert store.is_waiting("ses_1") is True

    seen_waiting_during_paste: List[bool] = []

    async def fake_paste(_state, _sid, text, opts):
        seen_waiting_during_paste.append(store.is_waiting("ses_1"))
        assert text == "yes, go ahead"
        assert opts.fresh_dialog_check is True and opts.owner_words is True
        return guarded_paste.PasteResult(pasted_bytes=len(text), stripped_count=0, submitted=True, sent_text=text)

    with patch.object(guarded_paste, "paste_through_gates", side_effect=fake_paste):
        ok = client.post("/api/v1/sessions/ses_1/response-question/reply", json={"fingerprint": fp, "text": "yes, go ahead"})
    assert ok.status_code == 200
    assert seen_waiting_during_paste == [False]
    assert store.is_waiting("ses_1") is False

    fp2 = "c" * 64
    store.set(response_questions.ResponseQuestion(
        id=response_questions.response_item_id("ses_1", fp2),
        session_id="ses_1",
        fingerprint=fp2,
        kind="question",
        question="Which branch?",
        body="Which branch?",
        created_at="2026-12-16T12:05:00+00:00",
    ))
    dis = client.post("/api/v1/sessions/ses_1/response-question/dismiss", json={"fingerprint": fp2})
    assert dis.status_code == 200
    assert store.is_waiting("ses_1") is False
