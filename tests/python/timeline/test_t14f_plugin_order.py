
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Callable, List, Sequence, Tuple

from src.core.pipeline import contract as C
from src.core.pipeline import plugin_db
from src.core.timeline import plugin
from tests.python.timeline.t14x_support import CONV, Script, _stamp, notice

SPAWNER = "aspawner0000000001"
X, N2, N3 = "a1111111111111111", "a2222222222222222", "a3333333333333333"


class FileScript(Script):

    def __init__(self, path: Path, file_key: str = "main", sidechain: bool = False) -> None:
        super().__init__(file_key=file_key, sidechain=sidechain)
        self.path, self.ends = path, []
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")

    def feed(self, record: Any) -> Any:
        events = super().feed(record)
        raw = json.dumps({"timestamp": _stamp(self.n), "isSidechain": self.side, **record}).encode()
        with self.path.open("ab") as handle:
            handle.write(raw + b"\n")
        self.ends.append(self.offset)
        return events


    def written(self, raw: bytes) -> None:
        with self.path.open("ab") as handle:
            handle.write(raw + b"\n")
        self.ends.append(self.offset)


def write_conversation(root: Path) -> Tuple[FileScript, FileScript]:
    main = FileScript(root / "main.jsonl")
    main.human()
    for run, status in (("toolu_r1", "killed"), ("toolu_r2", "completed")):
        main.queue("enqueue", notice(X, status=status, tool_use=run))
    for _ in range(2):
        main.queue("enqueue", notice(N2, tool_use="toolu_n2"))
    main.queue("enqueue", notice(N3))
    side = FileScript(root / "subagents" / f"agent-{SPAWNER}.jsonl", SPAWNER, True)
    side.human()
    for call_id, agent in (("toolu_r1", X), ("toolu_r2", X), ("toolu_n2", N2), ("toolu_n3", N3)):
        side.call("Agent", call_id, subagent_type="general-purpose")
        side.result(call_id, f"Async agent launched successfully. agentId: {agent}", {"isAsync": True, "status": "async_launched", "agentId": agent})
    return main, side


def deliver(conn: sqlite3.Connection, script: FileScript, kind: str, upto: int) -> None:
    event = C.Appended(conversation_id=CONV, family=C.FAMILY_CLAUDE, path=str(script.path), file_kind=kind, start=upto, end=upto, lines=(),
                       inherited_start=0, inherited_end=0, lineage=None, trigger="test")
    plugin._appended(conn, event)
    conn.commit()


def slices(script: FileScript, count: int) -> List[int]:
    ends = script.ends
    return sorted({ends[(len(ends) * (i + 1)) // count - 1] for i in range(count)})


def threads(conn: sqlite3.Connection) -> List[Tuple[Any, ...]]:
    rows = conn.execute("SELECT tool_use_id, status, end_off IS NOT NULL FROM threads WHERE thread_kind = 'agent' ORDER BY tool_use_id").fetchall()
    return [tuple(r) for r in rows]


def end_files(conn: sqlite3.Connection) -> List[str]:
    return [r[0] for r in conn.execute("SELECT e.file_key FROM threads t JOIN files e ON e.file_id = t.end_file_id WHERE t.thread_kind = 'agent' "
                                       "ORDER BY t.tool_use_id")]


EXPECTED = [("toolu_n2", "completed", 1), ("toolu_n3", "completed", 1), ("toolu_r1", "killed", 1), ("toolu_r2", "completed", 1)]


def run(tmp_path: Path, name: str, order: Callable[[sqlite3.Connection, FileScript, FileScript], None]) -> sqlite3.Connection:
    main, side = write_conversation(tmp_path / name)
    conn = plugin_db.open_db(tmp_path / name, plugin.TIMELINE)
    order(conn, main, side)
    return conn


def replay_order(conn: sqlite3.Connection, main: FileScript, side: FileScript) -> None:
    for edge in slices(main, 2):
        deliver(conn, main, C.FILE_CONVERSATION, edge)
    for edge in slices(side, 3):
        deliver(conn, side, C.FILE_SUBAGENT, edge)


def main_last_order(conn: sqlite3.Connection, main: FileScript, side: FileScript) -> None:
    for edge in slices(side, 3):
        deliver(conn, side, C.FILE_SUBAGENT, edge)
    for edge in slices(main, 2):
        deliver(conn, main, C.FILE_CONVERSATION, edge)


def test_a_replay_in_the_pipelines_order_closes_every_nested_agent_as_the_other_order_does(tmp_path: Path) -> None:
    replay = run(tmp_path, "replay", replay_order)
    other = run(tmp_path, "other", main_last_order)
    try:
        assert threads(replay) == EXPECTED
        assert threads(other) == threads(replay)
        assert end_files(replay) == ["main"] * 4
    finally:
        replay.close()
        other.close()


def test_a_reset_of_the_agent_file_after_a_replay_closes_the_agents_again(tmp_path: Path) -> None:
    main, side = write_conversation(tmp_path)
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE)
    try:
        replay_order(conn, main, side)
        plugin._reset(conn, C.FileReset(name="file_rewritten", conversation_id=CONV, family=C.FAMILY_CLAUDE, path=str(side.path),
                                        file_kind=C.FILE_SUBAGENT, consumed_end=side.offset, size=side.offset))
        conn.commit()
        assert threads(conn) == []
        for edge in slices(side, 2):
            deliver(conn, side, C.FILE_SUBAGENT, edge)
        assert threads(conn) == EXPECTED
    finally:
        conn.close()


def test_a_fork_head_split_across_deliveries_still_makes_no_run(tmp_path: Path) -> None:
    fork = "a7777777777777777"
    side = FileScript(tmp_path / "subagents" / f"agent-{fork}.jsonl", fork, True)
    side.fork_ref(fork)
    side.call("Agent", "toolu_F", subagent_type="fork")
    side.fork_started("toolu_F")
    side.call("Agent", "toolu_own", subagent_type="general-purpose")
    side.result("toolu_own", f"Async agent launched successfully. agentId: {X}", {"isAsync": True, "status": "async_launched", "agentId": X})
    conn = plugin_db.open_db(tmp_path, plugin.TIMELINE)
    try:
        for edge in side.ends:
            plugin._forget_context(plugin.real_path_of(str(side.path)))
            deliver(conn, side, C.FILE_SUBAGENT, edge)
        assert threads(conn) == [("toolu_own", "running", 0)]
    finally:
        conn.close()
