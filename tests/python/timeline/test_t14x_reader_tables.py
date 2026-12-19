
from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.pipeline import plugin_db
from src.core.timeline import index, index_read, plugin
from tests.python.timeline.t14x_support import CONV, Script
from tests.python.timeline.test_t14x_thread_ids import Rig

TEXT = ("PROMPTWORDS", "QUEUEDWORDS", "BODYWORDS", "RECIPIENTWORDS", "ARGSWORDS", "REPLYWORDS")
ASSISTANT = {"role": "assistant", "model": "m"}


def _ask(name: str, rig: Rig, *args: Any, **kwargs: Any) -> Optional[List[Dict[str, Any]]]:
    query = getattr(index_read, name, None)
    return query(rig.dir, CONV, *args, **kwargs) if query else None


def _text(rig: Rig, msg: str, stop: Optional[str], words: str = "REPLYWORDS") -> List[Any]:
    return rig.go("feed", {"type": "assistant", "message": {**ASSISTANT, "id": msg, "stop_reason": stop,
                                                           "content": [{"type": "text", "text": words}]}})


def _span(rig: Rig, before: int) -> tuple:
    return before, rig.script.offset


def _agent_file(rig: Rig) -> None:
    rig.script = Script(file_key="a1")
    rig.file_id = index.add_file(rig.conn, rig.conv_id, "/x/agent-a1.jsonl", "a1", "agent")



def test_a_prompt_row_carries_its_span_turn_origin_and_the_typed_flag(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    before = rig.script.offset
    rig.go("human", "PROMPTWORDS one")
    typed_span = _span(rig, before)
    before = rig.script.offset
    rig.go("user", "peer text BODYWORDS", isMeta=True, origin={"kind": "peer", "name": "RECIPIENTWORDS", "msg_id": "m1"})
    peer_span = _span(rig, before)
    rig.go("feed", {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "QUEUEDWORDS", "commandMode": "prompt"}})
    rows = _ask("prompts", rig)
    assert rows is not None and [(r["origin"], r["origin_source"], r["typed"]) for r in rows] == [
        ("queued", "harness", False), ("crosstalk", "harness", False), ("human", "harness", True)]
    assert (rows[1]["start_off"], rows[1]["off"]) == peer_span and (rows[2]["start_off"], rows[2]["off"]) == typed_span
    assert rows[2]["turn"] == typed_span[1] and rows[2]["chars"] == len("PROMPTWORDS one") and rows[1]["side"] is False
    assert [r["origin"] for r in _ask("prompts", rig, typed=True) or []] == ["human"]
    assert [r["origin"] for r in _ask("prompts", rig, origins=["crosstalk", "swarm"]) or []] == ["crosstalk"]
    assert _ask("prompts", rig, origins=[]) == []


def test_a_sidechain_prompt_is_flagged_and_a_sub_agent_files_prompts_write_no_row(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "first")
    rig.script.side = True
    rig.go("user", "side prompt", origin={"kind": "human"})
    rig.script.side = False
    rows = _ask("prompts", rig)
    assert rows is not None and [(r["typed"], r["side"], r["turn"] is None) for r in rows] == [(False, True, True), (True, False, False)]
    assert [r["side"] for r in _ask("prompt_turns", rig) or []] == [False]
    _agent_file(rig)
    rig.go("human", "agent prompt")
    rig.go("user", "peer", isMeta=True, origin={"kind": "peer"})
    assert rig.conn.execute("SELECT COUNT(*) FROM prompts WHERE file_id = ?", (rig.file_id,)).fetchone()[0] == 0


def test_prompts_come_newest_first_and_are_bounded(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    offsets = []
    for number in range(5):
        rig.go("human", f"p{number}")
        offsets.append(rig.script.offset)
    assert [r["off"] for r in _ask("prompts", rig, limit=3) or []] == offsets[::-1][:3]
    assert len(_ask("prompts", rig, limit=10**9) or []) == 5
    assert index_read.MAX_CALL_ROWS == 2000



def test_a_closed_turn_names_its_end_line_and_its_final_reply_message_and_span(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "PROMPTWORDS")
    rig.go("call", "Read", "t1", file_path="/x")
    rig.go("result", "t1", "ok")
    start = rig.script.offset
    _text(rig, "msg_answer", None, "REPLYWORDS part one")
    _text(rig, "msg_answer", "end_turn", "REPLYWORDS part two")
    end = rig.script.offset
    rows = _ask("prompt_turns", rig)
    assert rows is not None and len(rows) == 1
    row = rows[0]
    assert (row["reply_msg"], row["reply_start"], row["reply_off"], row["reply_final"]) == ("msg_answer", start, end, True)
    assert (row["ended_off"], row["end_via"], row["end_kind"], row["replies"]) == (end, "stop_reason", "normal", 2)


def test_a_turn_closed_by_a_stop_hook_with_no_final_reply_keeps_its_last_reply_and_stays_inside_its_turn(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "PROMPTWORDS one")
    _text(rig, "msg_first", None)
    _text(rig, "msg_last", None)
    rig.go("feed", {"type": "system", "subtype": "stop_hook_summary"})
    hook_end = rig.script.offset
    rig.go("human", "PROMPTWORDS two")
    _text(rig, "msg_next", "end_turn")
    rows = _ask("prompt_turns", rig)
    assert rows is not None and len(rows) == 2
    newest, oldest = rows
    assert (newest["reply_msg"], newest["reply_final"]) == ("msg_next", True)
    assert (oldest["reply_msg"], oldest["reply_final"], oldest["end_via"], oldest["ended_off"]) == ("msg_last", False, "stop_hook", hook_end)
    assert oldest["reply_off"] < hook_end


def test_the_first_final_reply_is_kept_and_a_later_record_of_its_message_or_a_sidechain_reply_changes_nothing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "PROMPTWORDS")
    _text(rig, "msg_one", "end_turn")
    answer = ("reply_msg", "reply_start", "reply_off", "reply_final", "ended_off")
    kept = [{key: row[key] for key in answer} for row in _ask("prompt_turns", rig) or []]
    _text(rig, "msg_one", None, "late REPLYWORDS")
    rig.script.side = True
    _text(rig, "msg_side", "end_turn")
    rig.script.side = False
    assert kept and [{key: row[key] for key in answer} for row in _ask("prompt_turns", rig) or []] == kept
    assert kept[0]["reply_msg"] == "msg_one" and kept[0]["reply_final"] is True


def test_an_interrupted_turn_has_an_end_line_and_no_answer_and_an_open_turn_has_neither(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "PROMPTWORDS")
    rows = _ask("prompt_turns", rig)
    assert rows is not None and (rows[0]["ended_off"], rows[0]["reply_msg"], rows[0]["reply_final"]) == (None, None, None)
    rig.go("user", [{"type": "text", "text": "[Request interrupted by user]"}])
    rows = _ask("prompt_turns", rig)
    assert rows is not None
    assert (rows[0]["ended_off"], rows[0]["end_kind"], rows[0]["reply_msg"]) == (rig.script.offset, "interrupted", None)


def test_a_queued_prompt_belongs_to_the_turn_already_running(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "PROMPTWORDS")
    rig.go("feed", {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "QUEUEDWORDS", "commandMode": "prompt"}})
    _text(rig, "msg_a", "end_turn")
    rows = _ask("prompt_turns", rig, origins=["queued"])
    assert rows is not None and [(r["origin"], r["reply_msg"], r["reply_final"]) for r in rows] == [("queued", "msg_a", True)]



def test_a_sendmessage_call_row_is_filled_by_its_result_with_both_spans_and_the_success_flag(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "go")
    call_start = rig.script.offset
    rig.go("call", "SendMessage", "s1", to="RECIPIENTWORDS", message="BODYWORDS")
    call_end = rig.script.offset
    rows = _ask("send_calls", rig)
    assert rows is not None and [(r["tool_use_id"], r["res_off"], r["success"], r["ok"]) for r in rows] == [("s1", None, None, None)]
    res_start = rig.script.offset
    rig.go("result", "s1", "queued", {"success": True, "msg_id": "m-1"})
    res_end = rig.script.offset
    rig.go("result", "s1", "again", {"success": False})
    rig.go("call", "Read", "r1", file_path="/x")
    rig.go("result", "r1", "ok", {"success": True})
    rig.go("call", "SendMessage", "s2", to="x", message="y")
    rig.go("result", "s2", "no", {"success": False})
    rig.go("call", "SendMessage", "s3", to="x", message="y")
    rig.go("result", "s3", "bare")
    rows = _ask("send_calls", rig)
    assert rows is not None
    by_id = {r["tool_use_id"]: r for r in rows}
    assert [r["tool_use_id"] for r in rows] == ["s3", "s2", "s1"]
    assert (by_id["s1"]["start_off"], by_id["s1"]["off"], by_id["s1"]["res_start"], by_id["s1"]["res_off"]) == (call_start, call_end, res_start, res_end)
    assert (by_id["s1"]["success"], by_id["s2"]["success"], by_id["s3"]["success"]) == (True, False, None)
    assert by_id["s1"]["ok"] is True


def test_a_sendmessage_in_a_sidechain_record_is_kept_flagged_and_an_agent_files_is_not(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "go")
    rig.script.side = True
    rig.go("call", "SendMessage", "s1", to="x", message="y")
    rig.go("result", "s1", "queued", {"success": True})
    rig.script.side = False
    rows = _ask("send_calls", rig)
    assert rows is not None and [(r["side"], r["success"]) for r in rows] == [(True, True)]
    _agent_file(rig)
    rig.go("call", "SendMessage", "s9", to="x", message="y")
    assert rig.conn.execute("SELECT COUNT(*) FROM send_calls WHERE file_id = ?", (rig.file_id,)).fetchone()[0] == 0



def test_a_skill_call_and_a_slash_command_are_skill_fires_with_their_names(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "go")
    start = rig.script.offset
    rig.go("call", "Skill", "k1", skill="my-skill:sub", args="ARGSWORDS")
    end = rig.script.offset
    rig.go("call", "Skill", "k2", skill="not an identifier")
    rig.go("user", "<command-name>/deploy</command-name>\n<command-args>ARGSWORDS</command-args>")
    rig.go("user", "<command-message>review is running</command-message>\n<command-name>/review-pr</command-name>")
    rig.go("user", "<command-name>/clear</command-name>")
    rig.go("user", "<local-command-stdout>deployed</local-command-stdout>")
    rows = _ask("skill_fires", rig)
    assert rows is not None and [(r["source"], r["name"]) for r in rows] == [
        ("slash", "clear"), ("slash", "review-pr"), ("slash", "deploy"), ("tool_use", "my-skill:sub")]
    assert (rows[-1]["start_off"], rows[-1]["off"]) == (start, end) and rows[-1]["t"]


def test_skill_fires_take_the_main_chain_only(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "go")
    rig.script.side = True
    rig.go("call", "Skill", "k1", skill="from-side")
    rig.go("user", "<command-name>/from-side</command-name>")
    rig.script.side = False
    _agent_file(rig)
    rig.go("call", "Skill", "k2", skill="from-agent")
    assert rig.conn.execute("SELECT COUNT(*) FROM skill_fires").fetchone()[0] == 0
    assert _ask("skill_fires", rig) == []


def test_send_and_skill_rows_come_newest_first_and_are_bounded(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "go")
    for number in range(4):
        rig.go("call", "SendMessage", f"s{number}", to="x", message="y")
        rig.go("call", "Skill", f"k{number}", skill=f"sk{number}")
    assert [r["tool_use_id"] for r in _ask("send_calls", rig, limit=2) or []] == ["s3", "s2"]
    assert [r["name"] for r in _ask("skill_fires", rig, limit=2) or []] == ["sk3", "sk2"]



def _dump(rig: Rig) -> str:
    parts: List[str] = []
    for query in ("SELECT * FROM prompts", "SELECT * FROM send_calls", "SELECT * FROM skill_fires",
                  "SELECT ended_off, reply_msg, reply_start, reply_off, reply_final FROM turns"):
        try:
            parts += [str(value) for row in rig.conn.execute(query) for value in row]
        except sqlite3.OperationalError:
            parts.append("no such table or column")
    return "|".join(parts)


def test_the_reader_tables_hold_no_text(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "PROMPTWORDS typed")
    rig.go("feed", {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "QUEUEDWORDS", "commandMode": "prompt"}})
    rig.go("user", "peer BODYWORDS", isMeta=True, origin={"kind": "peer", "name": "RECIPIENTWORDS", "body": "BODYWORDS", "msg_id": "m1"})
    rig.go("call", "SendMessage", "s1", to="RECIPIENTWORDS", message="BODYWORDS")
    rig.go("result", "s1", "BODYWORDS queued", {"success": True, "msg_id": "m1", "message": "BODYWORDS"})
    rig.go("call", "Skill", "k1", skill="my-skill", args="ARGSWORDS")
    rig.go("user", "<command-name>/deploy</command-name>\n<command-args>ARGSWORDS</command-args>")
    _text(rig, "msg_a", "end_turn", "REPLYWORDS everything")
    dump = _dump(rig)
    assert "no such table" not in dump, "the tables and columns exist"
    assert not [word for word in TEXT if word in dump]
    assert (len(_ask("prompts", rig) or []), len(_ask("send_calls", rig) or []), len(_ask("skill_fires", rig) or [])) == (3, 1, 2)


def test_a_replayed_line_writes_the_same_rows(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    start = rig.script.offset
    events = rig.go("human", "PROMPTWORDS")
    rig.land(events, start)
    call_start = rig.script.offset
    events = rig.go("call", "Skill", "k1", skill="s")
    rig.land(events, call_start)
    assert (len(_ask("prompts", rig) or []), len(_ask("skill_fires", rig) or [])) == (1, 1)


def test_a_file_reset_clears_the_reader_rows_and_the_turn_answer(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.go("human", "go")
    rig.go("call", "SendMessage", "s1", to="x", message="y")
    rig.go("call", "Skill", "k1", skill="s")
    index.drop_file_rows(rig.conn, rig.file_id)
    rig.conn.commit()
    assert (_ask("prompts", rig), _ask("send_calls", rig), _ask("skill_fires", rig)) == ([], [], [])


def test_a_v2_index_drops_the_reader_rows_and_a_replay_rebuilds_them(tmp_path: Path) -> None:
    db = tmp_path / "timeline.db"
    seed = plugin_db.open_db(tmp_path, dataclasses.replace(plugin.TIMELINE, schema_version=2), path=db)
    seed.execute("INSERT INTO convs (conv, family) VALUES ('stale', 'claude')")
    try:
        seed.execute("INSERT INTO prompts VALUES (1, 1, 5, 0, 1, 't', 5, 'human', 'harness', 1, 3, 0)")
        seed.execute("INSERT INTO skill_fires VALUES (1, 1, 5, 0, 1, 't', 'tool_use', 'stale-skill')")
    except sqlite3.OperationalError:
        pass
    seed.commit()
    seed.close()
    from tests.python.timeline.test_cold_index import _appended, _record, _write
    transcript = tmp_path / f"{CONV}.jsonl"
    data = _write(transcript, [
        _record("user", 1, message={"role": "user", "content": "go"}, origin={"kind": "human"}, promptSource="typed"),
        _record("assistant", 2, message={"role": "assistant", "model": "m", "id": "m1", "stop_reason": "end_turn",
                                         "content": [{"type": "text", "text": "REPLYWORDS"}]}),
    ])
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE, path=db)
    try:
        plugin.TIMELINE.on_events(conn, (_appended(transcript, data),))
        conn.commit()
    finally:
        conn.close()
    check = sqlite3.connect(db)
    try:
        assert check.execute("SELECT COUNT(*), SUM(typed) FROM prompts").fetchone() == (1, 1)
        assert check.execute("SELECT COUNT(*) FROM skill_fires").fetchone()[0] == 0
        assert check.execute("SELECT reply_msg, reply_final FROM turns").fetchall() == [("m1", 1)]
    finally:
        check.close()
