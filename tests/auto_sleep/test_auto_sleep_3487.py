
from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from src.core.agent_manifests import engine
from src.core.attention.transcript_facts import classify_transcript_records
from src.core.layouts.lease import LEASES, SESSION_LEASES
from src.core.timeline.extract import ExtractContext, extract_line
from src.core.timeline.facts_adapter import facts_from_state
from src.core.timeline.fold import ConvState, fold_record
from tests.test_auto_sleep_sleeper import _add, _config, _run, world  # noqa: F401


def _fold_records(records):
    state = ConvState(conv="c-3487", retain_bytes=None)
    ctx = ExtractContext(conv="c-3487")
    offset = 0
    for rec in records:
        raw = (json.dumps(rec) + "\n").encode("utf-8")
        offset += len(raw)
        events = extract_line(ctx, raw, offset)
        fold_record(state, rec, events, offset)
    return facts_from_state(state, now=datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc))


def test_open_window_and_active_layout_lease_do_not_block_auto_sleep(world):
    sid, uuid = _add(world, n=1)
    world.manager._registry.subscribers[sid] = [object()]
    LEASES.renew("layout-active-3487")
    SESSION_LEASES.renew(uuid)
    try:
        assert _run(world) == [uuid]
    finally:
        LEASES.release("layout-active-3487")
        SESSION_LEASES.release(uuid)


def test_keep_awake_still_blocks_open_window(world):
    sid, uuid = _add(world, n=1)
    world.manager._registry.subscribers[sid] = [object()]
    _config(world, auto_sleep={"keep_awake": [uuid]})
    assert _run(world) == []
    assert world.sleeper.verdict_for(sid).code == "keep_awake_list"


def test_removed_task_notification_clears_queued_reinvoke_in_walk_and_timeline():
    notice = (
        "<task-notification>\n<task-id>b2u6pst3h</task-id>\n"
        "<tool-use-id>toolu_01TestSyntheticToolUse0001</tool-use-id>\n"
        "<status>killed</status>\n</task-notification>"
    )
    records = [
        {"type": "system", "subtype": "turn_duration", "durationMs": 5000, "timestamp": "2026-12-02T05:59:44.342Z"},
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-12-04T04:42:50.384Z", "content": notice},
        {"type": "queue-operation", "operation": "remove", "timestamp": "2026-12-04T04:42:50.463Z", "content": notice, "reason": "delivered_to_agent"},
    ]
    walk_facts = classify_transcript_records(records)
    fold_facts = _fold_records(records)
    assert walk_facts.queued_reinvoke is False
    assert fold_facts.queued_reinvoke is False


def test_unremoved_sibling_notification_stays_queued_reinvoke():
    first = "<task-notification><task-id>t1</task-id><status>killed</status></task-notification>"
    second = "<task-notification><task-id>t2</task-id><status>completed</status></task-notification>"
    records = [
        {"type": "system", "subtype": "turn_duration", "durationMs": 5000, "timestamp": "2026-12-04T04:00:00.000Z"},
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-12-04T04:42:50.000Z", "content": first},
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-12-04T04:42:51.000Z", "content": second},
        {"type": "queue-operation", "operation": "remove", "timestamp": "2026-12-04T04:42:52.000Z", "content": first},
    ]
    assert classify_transcript_records(records).queued_reinvoke is True
    assert _fold_records(records).queued_reinvoke is True

    records.append({"type": "queue-operation", "operation": "popAll", "timestamp": "2026-12-04T04:42:53.000Z"})
    assert classify_transcript_records(records).queued_reinvoke is False
    assert _fold_records(records).queued_reinvoke is False


def test_remove_with_different_body_matches_by_task_id_without_type_error():
    enq = "<task-notification><task-id>t9</task-id><status>completed</status><summary>a</summary></task-notification>"
    rem = "<task-notification><task-id>t9</task-id><status>completed</status><summary>b</summary></task-notification>"
    records = [
        {"type": "system", "subtype": "turn_duration", "durationMs": 5000, "timestamp": "2026-12-04T04:00:00.000Z"},
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-12-04T04:42:50.000Z", "content": enq},
        {"type": "queue-operation", "operation": "remove", "timestamp": "2026-12-04T04:42:51.000Z", "content": rem},
    ]
    assert classify_transcript_records(records).queued_reinvoke is False
    assert _fold_records(records).queued_reinvoke is False


def test_agy_manifest_classifies_question_working_and_idle_screens():
    manifest = engine.identify(42, {42: 1}, {42: "agy --model gemini-4-neon-high"})
    assert manifest is not None and manifest.id == "agy"

    question_screen = "\n".join([
        "Question",
        "──────────────────────────────────────────────────",
        "Question 1/2: What did you mean by \"from here\"?",
        "> 1. (Recommended) Pull real MCP servers",
        "  2. Paste URL",
        "  ↑/↓ Navigate · → Next · enter Select · esc Skip · ctrl+r Review",
        "auto · Gemini 4 Neon (High) · ▓▓▓▓░░░░░░ 39% · quota 79%",
    ])
    q_match = engine.evaluate(manifest, question_screen)
    assert q_match is not None and q_match.state == "blocked" and q_match.rule == "question_blocked"

    spinner_screen = "\n".join([
        "● Running (pytest)",
        "⣟  Running command...",
        "└ Tip: Press ctrl+b to send a long task to the background.",
        "──────────────────────────────────────────────────",
        ">",
        "──────────────────────────────────────────────────",
        "auto · Gemini 4 Neon (High) · ▓▓░░░░░░░░ 16% · quota 72%",
    ])
    s_match = engine.evaluate(manifest, spinner_screen)
    assert s_match is not None and s_match.state == "working" and s_match.rule == "spinner_working"

    bg_running_screen = "\n".join([
        "──────────────────────────────────────────────────",
        ">",
        "──────────────────────────────────────────────────",
        "  ● [19:06:47] ./tools/pwlock.sh 260 sh -c ... running",
        "──────────────────────────────────────────────────",
        "auto · Gemini 4 Neon (High) · ▓▓▓▓▓░░░░░ 45% · quota 72%",
    ])
    bg_match = engine.evaluate(manifest, bg_running_screen)
    assert bg_match is not None and bg_match.state == "working" and bg_match.rule == "spinner_working"

    idle_screen = "\n".join([
        "All done.",
        "──────────────────────────────────────────────────",
        ">",
        "──────────────────────────────────────────────────",
        "auto · Gemini 4 Neon (High) · ▓▓░░░░░░░░ 16% · quota 72%",
    ])
    i_match = engine.evaluate(manifest, idle_screen)
    assert i_match is not None and i_match.state == "idle" and i_match.rule == "idle_prompt"

    needs_you_screen = idle_screen + " · needs you"
    assert engine.evaluate(manifest, needs_you_screen) is None
