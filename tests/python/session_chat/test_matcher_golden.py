
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List

from src.core.session_chat import receipts, states
from tests.python.session_chat.chat_helpers import CONV_A, CONV_B, SESSION, MemoryStore, Transcript, feed_for, submitted_row

WRAPPED_BODY = "line one\nline two\nline three\nline four"


def _wrapped(body: str) -> str:
    return f'\n\n<pasted_content id="ab12">\n{body}\n</pasted_content id="ab12">\n'


def _offset_of(row: Dict[str, Any]) -> str:
    return str(row["bound_event"]).split(":")[2]


def test_the_matcher_binds_only_the_owners_own_records(tmp_path: Path) -> None:
    a, b = Transcript(tmp_path, CONV_A), Transcript(tmp_path, CONV_B)
    a.human("an older prompt")
    a.reply("an older answer")
    store, feed = MemoryStore(), feed_for(a, b)
    deps = receipts.Deps(store=store, feed=feed, notify=lambda _uuid: None)

    def settle() -> Dict[str, Dict[str, Any]]:
        asyncio.run(receipts.reconcile(deps, SESSION))
        return {r["id"]: r for r in store.for_session(SESSION)}

    first = submitted_row(store, feed, "yes")
    a.queue("enqueue", "<task-notification>a background task ended</task-notification>")
    a.channel("yes")
    own_yes = a.human("yes")
    a.reply("done")
    rows = settle()
    assert (rows[first["id"]]["state"], _offset_of(rows[first["id"]])) == (states.ANSWERED, str(own_yes))

    second, third = submitted_row(store, feed, "yes"), submitted_row(store, feed, "yes")
    a.human("typed in the terminal")
    yes_a = a.human("yes")
    a.reply("one")
    yes_b = a.human("yes")
    a.reply("two")
    rows = settle()
    assert [(_offset_of(rows[r["id"]]), rows[r["id"]]["state"]) for r in (second, third)] == [
        (str(yes_a), states.ANSWERED), (str(yes_b), states.ANSWERED)]

    wrapped = submitted_row(store, feed, WRAPPED_BODY)
    pasted = a.human(_wrapped(WRAPPED_BODY))
    a.reply("read it")
    rows = settle()
    assert (rows[wrapped["id"]]["state"], _offset_of(rows[wrapped["id"]])) == (states.ANSWERED, str(pasted))

    held = submitted_row(store, feed, "later")
    a.working_reply("still working")
    a.queue("enqueue", "<task-notification>another task ended</task-notification>")
    enqueue = a.queue("enqueue", "later")
    assert settle()[held["id"]]["state"] == states.HELD_BY_CLAUDE
    a.queue("dequeue")
    a.queue("dequeue")
    queued_prompt = a.human("later")
    a.reply("now")
    rows = settle()
    assert (rows[held["id"]]["state"], _offset_of(rows[held["id"]])) == (states.ANSWERED, str(queued_prompt))
    assert rows[held["id"]]["queue_event"].split(":")[2] == str(enqueue)

    moved = submitted_row(store, feed, "switch")
    a.continued_in(CONV_B)
    first_in_b = b.human("switch")
    b.reply("in the new conversation")
    rows = settle()
    assert (rows[moved["id"]]["conv"], rows[moved["id"]]["state"], _offset_of(rows[moved["id"]])) == (CONV_B, states.ANSWERED, str(first_in_b))
    assert first_in_b < int(rows[moved["id"]]["sent_at_pos"])

    feed_current: List[Any] = [CONV_B]
    late = submitted_row(store, feed_for(a, b, conv_of_session=feed_current), "never seen")
    b.human("something else")
    b.reply("answered something else")
    assert settle()[late["id"]]["state"] == states.UNCERTAIN
    b.human("never seen")
    b.reply("fine")
    assert settle()[late["id"]]["state"] == states.ANSWERED
