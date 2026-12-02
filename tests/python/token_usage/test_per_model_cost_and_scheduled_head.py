
from __future__ import annotations

import json
from pathlib import Path

from src.core import scheduled_tasks
from src.core.session_token_usage import model_table
from src.core.session_token_usage.cache import TranscriptTotals
from src.core.session_token_usage.reader import SessionSubject, read_session_token_usage
from src.core.session_token_usage.totals_codec import decode_totals, encode_totals


def _claude_turn(msg_id: str, model: str, inp: int, out: int) -> str:
    return json.dumps({
        "type": "assistant",
        "message": {
            "id": msg_id,
            "role": "assistant",
            "model": model,
            "usage": {
                "input_tokens": inp,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
                "output_tokens": out,
            },
        },
    })


def test_m5_claude_model_switch_prices_each_model_at_its_own_rate(tmp_path: Path):
    uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    corpus = tmp_path / "projects"
    proj = corpus / "-tmp-switch"
    proj.mkdir(parents=True)
    lines = [
        _claude_turn("m1", "claude-haiku-4-5", inp=1_000_000, out=1_000_000),
        _claude_turn("m2", "claude-opus-5", inp=100_000, out=100_000),
    ]
    (proj / f"{uuid}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    usage = read_session_token_usage(SessionSubject("claude", uuid, None), projects_dir=corpus)
    assert usage.state == "ok"
    assert usage.model == "claude-opus-5"
    assert usage.input_tokens == 1_100_000
    assert usage.output_tokens == 1_100_000
    assert usage.cost_estimate_usd == 9.0

    totals = TranscriptTotals().plus_usage(
        {"input_tokens": 100, "output_tokens": 50}, model="claude-haiku-4-5", message_id="m1"
    ).plus_usage(
        {"input_tokens": 20, "output_tokens": 10}, model="claude-opus-5", message_id="m2"
    )
    round_tripped = decode_totals(json.loads(json.dumps(encode_totals(totals))))
    assert round_tripped == totals
    assert round_tripped.by_model == {
        "claude-haiku-4-5": (100, 0, 0, 50),
        "claude-opus-5": (20, 0, 0, 10),
    }


def test_m5_claude_slash_model_switch_before_next_turn_does_not_reprice_history(tmp_path: Path):
    uuid = "11111111-aaaa-bbbb-cccc-222222222222"
    corpus = tmp_path / "projects"
    proj = corpus / "-tmp-slash"
    proj.mkdir(parents=True)
    lines = [
        _claude_turn("m1", "claude-haiku-4-5", inp=1_000_000, out=0),
        json.dumps({"type": "system", "subtype": "local_command", "content": "Set model to `Opus 5` for this session only"}),
    ]
    (proj / f"{uuid}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    usage = read_session_token_usage(SessionSubject("claude", uuid, None), projects_dir=corpus)
    assert usage.state == "ok"
    assert usage.model == "claude-opus-5"
    assert usage.cost_estimate_usd == 1.0


def test_m5_codex_model_switch_prices_each_model_at_its_own_rate(tmp_path: Path, monkeypatch):
    uuid = "33333333-4444-5555-6666-777777777777"
    lines = [
        json.dumps({"type": "session_meta", "payload": {"id": uuid, "cwd": "/tmp"}}),
        json.dumps({"type": "turn_context", "payload": {"turn_id": "t0", "model": "gpt-5-nano"}}),
        json.dumps({"type": "event_msg", "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": {"input_tokens": 1_000_000, "cached_input_tokens": 0, "cache_write_input_tokens": 0, "output_tokens": 1_000_000},
                "last_token_usage": {"input_tokens": 1_000_000, "output_tokens": 1_000_000},
                "model_context_window": 400_000,
            },
        }}),
        json.dumps({"type": "turn_context", "payload": {"turn_id": "t1", "model": "gpt-6-astra"}}),
        json.dumps({"type": "event_msg", "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": {"input_tokens": 1_100_000, "cached_input_tokens": 0, "cache_write_input_tokens": 0, "output_tokens": 1_100_000},
                "last_token_usage": {"input_tokens": 100_000, "output_tokens": 100_000},
                "model_context_window": 400_000,
            },
        }}),
    ]
    rollout = tmp_path / f"rollout-2026-11-30-{uuid}.jsonl"
    rollout.write_text("\n".join(lines) + "\n", encoding="utf-8")

    usage = read_session_token_usage(SessionSubject("codex", uuid, None), rollout_path=str(rollout))
    assert usage.state == "ok"
    assert usage.model == "gpt-6-astra"
    assert usage.cost_estimate_usd == 6.45
    assert usage.cost_estimate_usd != model_table.estimate_cost_usd(
        "gpt-6-astra", input_tokens=1_100_000, cache_creation_input_tokens=0, cache_read_input_tokens=0, output_tokens=1_100_000
    )


def test_m6_scheduled_tasks_parses_enqueue_first_line_over_8kib(tmp_path: Path):
    tasks = tmp_path / "scheduled-tasks"
    projects = tmp_path / "projects"
    (tasks / "big-skill").mkdir(parents=True)
    (tasks / "big-skill" / "SKILL.md").write_text("---\nname: big-skill\ndescription: big\n---\nbody\n", encoding="utf-8")

    proj = projects / "-tmp-sched"
    proj.mkdir(parents=True)
    big_content = f'<scheduled-task name="big-skill" file="/x/SKILL.md">\n' + ("A" * 20_000)
    enqueue = {
        "type": "queue-operation",
        "operation": "enqueue",
        "timestamp": "2026-11-29T12:00:00.000Z",
        "sessionId": "big-1",
        "content": big_content,
    }
    raw_line = json.dumps(enqueue, separators=(",", ":"))
    assert len(raw_line.encode("utf-8")) > scheduled_tasks.HEAD_BYTES
    (proj / "big-1.jsonl").write_text(raw_line + "\n", encoding="utf-8")

    result = scheduled_tasks.ScheduledTaskReader(tasks_dir=tasks, projects_dir=projects).read()
    assert result.state == "ok"
    by_id = {t.id: t for t in result.tasks}
    assert by_id["big-skill"].runs_recorded == 1
    assert by_id["big-skill"].last_run_at == "2026-11-29T12:00:00Z"
