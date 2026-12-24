
from __future__ import annotations

import json
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional

import structlog

from src.plugins.taskmanager import answers as answer_wire, kinds, moves, plugin_answers, retell_rows, rich_ask, rules, sends, structured, triggers, wait_answers, waits
from src.plugins.taskmanager.roles import ask as carnivore_ask
from src.plugins.taskmanager.cards import flow
from src.plugins.taskmanager.rules import JOE, TaskManagerAnswered, TaskManagerAnswerInvalid, TaskManagerInvalid, TaskManagerNotFound
from src.plugins.taskmanager.wire import MSG_COLS, message_dict

if TYPE_CHECKING:
    from src.plugins.taskmanager.store import TaskManagerStore

logger = structlog.get_logger()

_SCAN_MAX = 500


@contextmanager
def _naming_item(item_id: int) -> Iterator[None]:
    try:
        yield
    except TaskManagerAnswerInvalid as exc:
        exc.question["item"] = item_id
        raise


def _refused_answered(row: Any) -> TaskManagerAnswered:
    if row["answered"] == rules.ANSWERED_SUPERSEDED:
        return TaskManagerAnswered(f"question {row['id']} was replaced by a newer question", rules.ANSWER_REASON_REPLACED)
    return TaskManagerAnswered(f"question {row['id']} is already answered", rules.ANSWER_REASON_ANSWERED)


class AnswerWriter:

    def __init__(self, store: "TaskManagerStore") -> None:
        self._store = store

    @staticmethod
    def _question(conn: Any, message_id: Any) -> Any:
        row = conn.execute(
            f"SELECT {MSG_COLS} FROM work_messages WHERE id = ? AND kind = 'question' "
            "AND item_id IN (SELECT id FROM work_items WHERE deleted = 0)", (message_id,)).fetchone() if isinstance(message_id, int) else None
        if row is None:
            raise TaskManagerNotFound(f"no Task Manager question {message_id}")
        return row

    @staticmethod
    def _answer_id(conn: Any, row: Any) -> Optional[int]:
        found = conn.execute("SELECT id FROM work_messages WHERE item_id = ? AND parts LIKE ? ORDER BY id DESC LIMIT 1",
                             (row["item_id"], f'{rich_ask.ANSWERS_TO_PREFIX}: {int(row["id"])},%')).fetchone()
        return int(found[0]) if found else None

    def read(self, message_id: int) -> Dict[str, Any]:
        with closing(self._store._read_connection()) as conn:
            row = self._question(conn, message_id)
            answer_id = self._answer_id(conn, row)
        context, _strings = structured.wire(row)
        return {"item": row["item_id"], "message": message_id, "typed": rich_ask.is_typed(row["parts"]),
                "ask": {"context": context, "questions": structured.form_of_row(row)},
                "answered": bool(row["answered"]), "answer_message_id": answer_id}

    def _replay(self, conn: Any, row: Any, answers: Any) -> Dict[str, Any]:
        if row["answered"] == rules.ANSWERED_SUPERSEDED:
            raise _refused_answered(row)
        standing = self._answer_id(conn, row)
        stored = conn.execute("SELECT parts FROM work_messages WHERE id = ?", (standing,)).fetchone() if standing else None
        try:
            checked = answer_wire.validate(structured.form_of_row(row), answers)
            same = stored is not None and json.loads(stored["parts"]) == json.loads(answer_wire.dump(row["id"], checked))
        except (TaskManagerInvalid, ValueError, TypeError):
            same = False
        if not same:
            raise _refused_answered(row)
        message = message_dict(conn.execute(f"SELECT {MSG_COLS} FROM work_messages WHERE id = ?", (standing,)).fetchone())
        return {"item": self._store.item(row["item_id"]), "message": message, "replayed": True}

    def submit(self, message_id: int, answers: Any, ack_through: Optional[int] = None) -> Dict[str, Any]:
        store = self._store
        with store._immediate() as conn:
            row = self._question(conn, message_id)
            if row["answered"]:
                return self._replay(conn, row, answers)
            questions = structured.form_of_row(row)
            with _naming_item(row["item_id"]):
                checked = answer_wire.validate(questions, answers)
            text = rules.clean_text(rules.stored_text(answer_wire.text_of(questions, checked)), "text", rules.MAX_MESSAGE)
            item = store._row(conn, row["item_id"])
            seq = store._next_seq(conn)
            kinds.acknowledge(conn, item["id"], None if moves.is_swarm_lane(item) else ack_through)
            triggers.resume_skipped(conn, item["id"], store._clock(), (triggers.SKIP_JOE,))
            conn.execute("UPDATE work_messages SET answered = 1, seq = ? WHERE id = ?", (seq, message_id))
            cur = conn.execute(
                "INSERT INTO work_messages (item_id, author, kind, text, created_at, seq, author_key, parts, seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
                (item["id"], JOE, rules.REPLY, text, store._clock(), seq, rules.OWNER_KEY, answer_wire.dump(message_id, checked)))
            conn.execute("UPDATE work_items SET seq = ? WHERE id = ?", (seq, item["id"]))
            if row["category"] not in carnivore_ask.CARNIVORE_CATEGORIES and sends.sendable(item):
                retell_rows.track(conn, item["id"], cur.lastrowid, store._clock())
            if (item["state"] == rules.REVIEW or (item["state"] == rules.WAITING and waits.on_owner(conn, item["id"]))) and row["category"] != carnivore_ask.WAIT_STUCK:
                flow.on_state_write(conn, item, rules.OPEN, JOE, store._clock(), None, working=False)
                conn.execute("UPDATE work_items SET state = ?, claude_done = 0, claude_working = 0, claude_working_by = '', "
                             "revision = revision + 1 WHERE id = ?", (rules.OPEN, item["id"]))
            carnivore = None
            if row["category"] in carnivore_ask.CARNIVORE_CATEGORIES:
                with _naming_item(item["id"]):
                    carnivore = {"category": row["category"], "choice": carnivore_ask.apply(
                        conn, item, row["category"], checked.get(carnivore_ask.QUESTION_ID, {}).get("choice", ""), store._clock(), checked)}
            store._mark(conn, item["id"], JOE, seq)
            message = message_dict(conn.execute(f"SELECT {MSG_COLS} FROM work_messages WHERE id = ?", (cur.lastrowid,)).fetchone())
        store._commit_notify(item["list_key"])
        store._acted_on(item["id"])
        logger.info("task_manager_form_answered", item=item["id"], question=message_id, answers=len(checked))
        return {"item": store.item(item["id"]), "message": message, **({"carnivore": carnivore} if carnivore else {})}

    def _auto_answer(self, conn: Any, row: Any, questions: Any, raw: Dict[str, Any], source: str) -> Dict[str, Any]:
        store, item_id = self._store, row["item_id"]
        checked = answer_wire.validate(questions, raw)
        text = rules.clean_text(rules.stored_text(answer_wire.text_of(questions, checked)), "text", rules.MAX_MESSAGE)
        seq = store._next_seq(conn)
        conn.execute("UPDATE work_messages SET answered = 1, seq = ? WHERE id = ?", (seq, row["id"]))
        cur = conn.execute(
            "INSERT INTO work_messages (item_id, author, kind, text, created_at, seq, author_key, parts, seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
            (item_id, rules.CLAUDE, kinds.INFO, text, store._clock(), seq, rules.CARNIVORE_KEY, answer_wire.dump(row["id"], checked, source)))
        conn.execute("UPDATE work_items SET seq = ? WHERE id = ?", (seq, item_id))
        sends.stamp_joe(conn, [item_id], seq)
        return message_dict(conn.execute(f"SELECT {MSG_COLS} FROM work_messages WHERE id = ?", (cur.lastrowid,)).fetchone())

    def answer_by_callback(self, item_id: int, result: str) -> Optional[Dict[str, Any]]:
        store = self._store
        with store._immediate() as conn:
            for row in conn.execute(f"SELECT {MSG_COLS} FROM work_messages WHERE item_id = ? AND kind = 'question' AND answered = 0 ORDER BY id DESC",
                                    (item_id,)).fetchall():
                if not rich_ask.is_typed(row["parts"]):
                    continue
                questions = structured.form_of_row(row)
                raw = wait_answers.callback_answers(questions, result)
                if raw is None:
                    continue
                message = self._auto_answer(conn, row, questions, raw, wait_answers.CALLBACK)
                list_key = store._row(conn, item_id)["list_key"]
                break
            else:
                return None
        store._commit_notify(list_key)
        logger.info("task_manager_wait_card_answered", item=item_id, question=row["id"], result=result)
        return {"item": store.item(item_id), "message": message, "question": row["id"]}

    def open_command_questions(self, claims: plugin_answers.Claims, limit: int = plugin_answers.LIST_MAX) -> List[Dict[str, Any]]:
        with closing(self._store._read_connection()) as conn:
            rows = conn.execute(f"SELECT {MSG_COLS} FROM work_messages WHERE kind = 'question' AND answered = 0 AND parts LIKE ? "
                                "AND item_id IN (SELECT id FROM work_items WHERE deleted = 0) ORDER BY id DESC LIMIT ?",
                                ('%"command"%', _SCAN_MAX)).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            question = plugin_answers.command_question(row)
            if question is not None and claims(question["command"]["text"]):
                out.append(plugin_answers.listed(row, question))
                if len(out) >= limit:
                    break
        return out

    def answer_by_plugin(self, item_id: int, message_id: int, option: str, plugin_id: str, claims: plugin_answers.Claims) -> Dict[str, Any]:
        store = self._store
        with store._immediate() as conn:
            row = self._question(conn, message_id)
            if int(row["item_id"]) != item_id:
                raise TaskManagerNotFound(f"no Task Manager question {message_id} on item {item_id}")
            if row["answered"]:
                raise _refused_answered(row)
            question = plugin_answers.command_question(row)
            if question is None or not claims(question["command"]["text"]):
                raise plugin_answers.TaskManagerNotClaimed(f"question {message_id} is not a command card {plugin_id} claims")
            if option not in plugin_answers.option_ids(question):
                raise TaskManagerInvalid(f"question {message_id} has no option {option!r}; its options are {', '.join(plugin_answers.option_ids(question))}")
            message = self._auto_answer(conn, row, [question], {question["id"]: {"choice": option}}, plugin_answers.source_of(plugin_id))
            list_key = store._row(conn, item_id)["list_key"]
        store._commit_notify(list_key)
        logger.info("task_manager_plugin_card_answered", item=item_id, question=message_id, option=option, cplug=plugin_id)
        return {"item": store.item(item_id), "message": message, "question": message_id}
