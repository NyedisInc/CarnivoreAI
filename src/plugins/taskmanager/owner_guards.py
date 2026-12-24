
from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple

from src.plugins.sdk import task_manager_seams as seams
from src.plugins.taskmanager import actor_log, answers, board, fork as forks, kinds, lane, lineage, review, review_lock, rules, write_guards
from src.plugins.taskmanager.cards import flow, state_log
from src.plugins.taskmanager.rules import CLAUDE, JOE, QUESTION, TaskManagerInvalid

_AGENT_OWN_SQL = "author = 'claude' AND COALESCE(author_key, '') NOT IN (?, ?, ?, ?) AND COALESCE(category, '') = ''"
_SYSTEM_KEYS = rules.SYSTEM_AUTHOR_KEYS
WITHDRAWN = "review withdrawn"
STORED_AS_ANSWER_TO = "stored_as_answer_to"
GUARD_NOTE = "owner_guard"
NOT_READY = "not ready for review (review means ready to be closed): "
REFUSED = "refused: "
FILES_ONLY_QUOTE = "(the owner's attached files)"


SAY_WHAT_CHANGED = "say_what_changed"
REVIEW_TEXT_NEEDED = "review_text_needed"
_REVIEW_TEXT_FIELDS = ("review_summary", "review_description")


class _RuleReason(str):

    rule: Optional[str] = None


def missing_review_text(row: Mapping[str, Any]) -> Optional[str]:
    missing = [f for f in _REVIEW_TEXT_FIELDS if not str(row[f] or "").strip()]
    if not missing:
        return None
    reason = _RuleReason(f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} empty: set {' and '.join(missing)} in the same "
                         "task_manager_update, a line for the card and what to look at, because the owner reads them to close the item")
    reason.rule = REVIEW_TEXT_NEEDED
    return reason


class ReplyPlan(NamedTuple):

    kind: Optional[str]
    quote: Optional[int]
    quote_text: str
    notify: bool
    said: Dict[str, Any]


def _is_form_submit(parts: str) -> bool:
    given = answers.wire(parts or "")
    return given is not None and not given.get("freeform")


def _answers_carnivore(conn: sqlite3.Connection, parts: str) -> bool:
    given = answers.wire(parts or "") or {}
    asked = conn.execute("SELECT author_key, category FROM work_messages WHERE id = ?", (given.get(answers.ANSWERS_TO, 0),)).fetchone()
    return asked is not None and (asked["author_key"] == rules.CARNIVORE_KEY or bool(asked["category"]))


def unanswered_owner_message(conn: sqlite3.Connection, item_id: int) -> Optional[sqlite3.Row]:
    owner = None
    for row in conn.execute("SELECT id, text, parts, created_at FROM work_messages WHERE item_id = ? AND author = ? ORDER BY id DESC", (item_id, JOE)):
        if board.round_wire(row["parts"] or "") is not None:
            return None
        if not _is_form_submit(row["parts"]):
            owner = row
            break
        if not _answers_carnivore(conn, row["parts"]):
            return None
    if owner is None:
        return None
    replied = conn.execute(f"SELECT 1 FROM work_messages WHERE item_id = ? AND {_AGENT_OWN_SQL} AND id > ? AND kind IN (?, ?) LIMIT 1",
                           (item_id, *_SYSTEM_KEYS, owner["id"], kinds.ANSWER, QUESTION)).fetchone()
    if replied is not None:
        return None
    handed = conn.execute("SELECT 1 FROM work_card_events WHERE item_id = ? AND kind = ? AND to_col = ? AND by NOT IN (?, ?) AND at > ? LIMIT 1",
                          (item_id, state_log.KIND, rules.REVIEW, actor_log.by_for(JOE), lineage.CARNIVORE, owner["created_at"])).fetchone()
    return None if handed is not None else owner


def unacknowledged_owner_message(conn: sqlite3.Connection, item_id: int) -> Optional[sqlite3.Row]:
    owner = conn.execute("SELECT id, parts, created_at FROM work_messages WHERE item_id = ? AND author = ? AND kind != ? ORDER BY id DESC LIMIT 1",
                         (item_id, JOE, kinds.COMMENT)).fetchone()
    if owner is None or board.round_wire(owner["parts"] or "") is not None:
        return None
    if _is_form_submit(owner["parts"]) and _answers_carnivore(conn, owner["parts"]):
        return None
    said = conn.execute(f"SELECT 1 FROM work_messages WHERE item_id = ? AND {_AGENT_OWN_SQL} AND id > ? LIMIT 1", (item_id, *_SYSTEM_KEYS, owner["id"])).fetchone()
    return None if said is not None else owner


def check_said(conn: sqlite3.Connection, row: Mapping[str, Any], actor: str, *, act: Optional[Any] = None, decided: Optional[Any] = None, changing: bool) -> None:
    if not changing or _exempt(row, actor, act, decided):
        return
    owner = unacknowledged_owner_message(conn, int(row["id"]))
    if owner is not None:
        raise TaskManagerInvalid(
            f"say what you did first: the owner's message {owner['id']} has no reply from you yet, so post task_manager_reply (kind answer, quote {owner['id']}) "
            "saying what you will change or did, then make this write", rule=SAY_WHAT_CHANGED)


def require_said(store: Any, item_id: int) -> None:
    with closing(store._read_connection()) as conn:
        row = conn.execute("SELECT id, lane, swarm_ref FROM work_items WHERE id = ?", (item_id,)).fetchone()
        if row is not None:
            check_said(conn, row, CLAUDE, changing=True)


def plan_reply(store: Any, item_id: int, kind: Optional[str], notify: bool, *, quote: Optional[int] = None, quote_text: str = "",
               has_files: bool = False) -> ReplyPlan:
    unchanged = ReplyPlan(kind, quote, quote_text, notify, {})
    if kind not in (None, kinds.INFO):
        return unchanged
    with closing(store._read_connection()) as conn:
        owner = unanswered_owner_message(conn, item_id)
    if owner is None:
        return unchanged
    message_id = int(owner["id"])
    if has_files:
        return unchanged._replace(said={GUARD_NOTE: (
            f"stored as info because it attaches files, but the owner's message {message_id} is still unanswered: answer it with "
            f"task_manager_reply kind answer quote {message_id} before you set review")})
    words = str(owner["text"] or "").strip()
    note = (f"stored as an answer to the owner's message {message_id}: an info posted while his newest message is unanswered is an answer "
            "(Joe, 2026-10-15). next time send kind answer with quote yourself")
    if notify:
        note += "; notify was dropped, an answer never marks the item unread"
    return ReplyPlan(kinds.ANSWER, message_id if words else None, "" if words else FILES_ONLY_QUOTE, False,
                     {STORED_AS_ANSWER_TO: message_id, GUARD_NOTE: note})


def review_blockers(conn: sqlite3.Connection, row: Mapping[str, Any], *, op: str = seams.UPDATE, written: Tuple[str, ...] = ()) -> List[str]:
    item_id = int(row["id"])
    reasons: List[str] = []
    owner = unanswered_owner_message(conn, item_id)
    if owner is not None:
        reasons.append(f"the owner's message {owner['id']} is unanswered: answer it with task_manager_reply kind answer quote {owner['id']}")
    asked = conn.execute(f"SELECT id FROM work_messages WHERE item_id = ? AND {_AGENT_OWN_SQL} AND kind = ? AND answered = 0 ORDER BY id",
                         (item_id, *_SYSTEM_KEYS, QUESTION)).fetchall()
    if asked:
        reasons.append(f"your question {', '.join(str(r['id']) for r in asked)} is still open: wait for his answer")
    stuck = review_lock.review_subtasks(conn, item_id)
    if stuck:
        reasons.append(review_lock.subtasks_sentence(stuck, "in review or done") + " (finish each and set it to review)")
    no_text = missing_review_text(row)
    if no_text is not None:
        reasons.append(no_text)
    reasons.extend(write_guards.reasons(conn, row, op=op, state_after=rules.REVIEW, written=written, texts=write_guards.item_texts(row)))
    return reasons


def _exempt(row: Mapping[str, Any], actor: str, act: Optional[Any], decided: Optional[Any]) -> bool:
    return actor != CLAUDE or act is not None or decided is not None or row["lane"] == lane.SWARM or bool(row["swarm_ref"])


def _refuse(reasons: List[str], stuck: Optional[List[Dict[str, Any]]] = None, *, opening: str = NOT_READY) -> None:
    if not reasons:
        return
    message = opening + "; ".join(reasons)
    if stuck:
        raise review_lock.locked(stuck, [], message)
    rule = next((r.rule for r in reasons if isinstance(r, _RuleReason) and r.rule), None)
    raise TaskManagerInvalid(message, rule=rule)


def _written(row: Mapping[str, Any], incoming: Mapping[str, Any]) -> Tuple[str, ...]:
    return tuple(str(v or "") for k, v in incoming.items() if v != row[k])


def check_write(conn: sqlite3.Connection, row: Mapping[str, Any], new_state: Optional[str], actor: str, *, op: str = seams.UPDATE,
                act: Optional[Any] = None, decided: Optional[Any] = None, review_fields: Optional[Mapping[str, Any]] = None) -> None:
    if _exempt(row, actor, act, decided):
        return
    incoming = {k: v for k, v in (review_fields or {}).items() if k in review.FIELDS}
    written = _written(row, incoming)
    if new_state == rules.REVIEW and row["state"] != rules.REVIEW:
        _refuse(review_blockers(conn, {**{k: row[k] for k in row.keys()}, **incoming}, op=op, written=written),
                review_lock.review_subtasks(conn, int(row["id"])))
        return
    texts = write_guards.item_texts({**{k: row[k] for k in row.keys()}, **incoming})
    found = write_guards.reasons(conn, row, op=op, state_after=new_state, written=written, texts=texts)
    _refuse(found, opening=NOT_READY if new_state == rules.REVIEW else REFUSED)


def check_fork_parent(conn: sqlite3.Connection, parent: sqlite3.Row, new_state: Optional[str], actor: str, *,
                      decided: Optional[Any], seq: int, now: float) -> None:
    if _exempt(parent, actor, None, decided):
        return
    if new_state == rules.REVIEW:
        _refuse(review_blockers(conn, parent, op=seams.FORK), review_lock.review_subtasks(conn, int(parent["id"])))
        return
    _refuse(write_guards.reasons(conn, parent, op=seams.FORK, state_after=new_state), opening=REFUSED)
    if new_state is None:
        withdraw_review(conn, parent, seq=seq, now=now, why="the agent forked an open task")


def withdraw_review(conn: sqlite3.Connection, row: Mapping[str, Any], *, seq: int, now: float, why: str) -> bool:
    if row["state"] != rules.REVIEW or row["lane"] == lane.SWARM or row["swarm_ref"]:
        return False
    flow.on_state_write(conn, row, rules.OPEN, CLAUDE, now, None, working=False, decided=lineage.Decided(lineage.CARNIVORE, f"{WITHDRAWN}: {why}"))
    forks.write_state(conn, int(row["id"]), forks.StateChange(rules.OPEN, False, False), seq=seq, now=now, claimant="")
    return True


def after_agent_post(conn: sqlite3.Connection, row: Mapping[str, Any], kind: str, text: str, author_key: str, *, seq: int, now: float) -> bool:
    if row["state"] != rules.REVIEW or author_key in _SYSTEM_KEYS:
        return False
    if kind == QUESTION:
        return withdraw_review(conn, row, seq=seq, now=now, why="the agent asked a question")
    if row["lane"] == lane.SWARM or row["swarm_ref"]:
        return False
    found = write_guards.reasons(conn, row, op=seams.REPLY, state_after=row["state"], written=(text,))
    return bool(found) and withdraw_review(conn, row, seq=seq, now=now, why="; ".join(found))


__all__ = ["GUARD_NOTE", "NOT_READY", "REFUSED", "REVIEW_TEXT_NEEDED", "SAY_WHAT_CHANGED", "check_said", "require_said", "unacknowledged_owner_message", "ReplyPlan", "STORED_AS_ANSWER_TO", "WITHDRAWN", "after_agent_post", "check_fork_parent", "check_write",
           "missing_review_text", "plan_reply", "review_blockers", "unanswered_owner_message", "withdraw_review"]
