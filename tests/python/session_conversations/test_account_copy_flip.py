
from __future__ import annotations

from contextlib import closing

from src.core.db import connect, db_path_for
from src.core.session_conversation_rebind import REBIND_WROTE
from src.plugins.save.offload import chain as offload_chain
from src.plugins.sdk import session_chains
from tests.s7_helpers import session_row
from tests.test_session_conversation_rebind import NAME

from .helpers import A_ID, B_ID, fork_lines, write_transcript
from .test_flip import MTIME, _flip, _settle, world  # noqa: F401


def test_the_row_follows_a_copy_written_seconds_after_the_original_and_keeps_both_in_its_chain(world):
    write_transcript(world.corpus, B_ID, fork_lines(A_ID), mtime=MTIME + 5)
    with closing(connect(db_path_for(world.state))) as conn:
        before = session_row(conn, NAME)
    assert _flip(world, B_ID).outcome == REBIND_WROTE
    _settle(world)
    with closing(connect(db_path_for(world.state))) as conn:
        after = session_row(conn, NAME)
        snapshot = session_chains.snapshot_from(conn)
    assert after["claude_session_uuid"] == B_ID and after["session_uuid"] == before["session_uuid"]
    assert after["id"] == before["id"] and after["tmux_name"] == before["tmux_name"]
    for column in ("title", "project_id", "agent_type"):
        assert after[column] == before[column]
    held = offload_chain.build(snapshot).chains[after["session_uuid"]]
    assert held[0] == B_ID and A_ID in held
    assert [c[2] for c, _f in world.submitted] == ["fork"]
