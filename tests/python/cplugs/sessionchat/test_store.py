
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.core.session_chat import states
from src.plugins.sdk import CplugStorage, StorageSpec
from src.plugins.sessionchat.store import MIGRATIONS, ChatStore

SESSION = "5e550000-0000-4000-9000-0000000000aa"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "cplugs" / "sessionchat"


@pytest.fixture
def store(folder: Path) -> ChatStore:
    return ChatStore(CplugStorage(folder, StorageSpec(db="sessionchat.db", migrations=MIGRATIONS)))


def _row(row_id: str, body: str = "yes") -> dict:
    return {"id": row_id, "session_uuid": SESSION, "body": body, "state": states.QUEUED, "ids": "[]", "after": 0}


def test_a_read_creates_no_file_and_a_write_makes_it(store: ChatStore, folder: Path) -> None:
    assert store.for_session(SESSION) == [] and store.get("cr_1") is None and store.pending(SESSION) == []
    assert not (folder / "sessionchat.db").exists()
    store.insert(_row("cr_1"))
    assert (folder / "sessionchat.db").exists()


def test_rows_round_trip_in_send_order_with_every_column(store: ChatStore) -> None:
    first, second = store.insert(_row("cr_1", "one")), store.insert(_row("cr_2", "two"))
    assert first["seq"] < second["seq"] and [r["id"] for r in store.for_session(SESSION)] == ["cr_1", "cr_2"]
    updated = store.update("cr_1", state=states.SUBMITTED, conv="c", after=120, after_serial="u-9", bound_event="c:main:5:0:u-9")
    assert (updated["state"], updated["after"], updated["after_serial"], updated["body"]) == (states.SUBMITTED, 120, "u-9", "one")
    assert [r["id"] for r in store.for_session(SESSION, frozenset({states.SUBMITTED}))] == ["cr_1"]
    assert store.claimed_events(SESSION) == {"c:main:5:0:u-9"} and store.sessions_with(frozenset({states.QUEUED})) == [SESSION]
    assert store.update("cr_missing", state=states.FAILED) is None


def test_an_unknown_or_protected_column_is_refused(store: ChatStore) -> None:
    store.insert(_row("cr_1"))
    for name in ("nope", "id", "session_uuid", "body; DROP TABLE chat_rows"):
        with pytest.raises(ValueError):
            store.update("cr_1", **{name: "x"})


def test_the_claim_moves_a_row_once_and_held_is_queued_with_a_reason(store: ChatStore) -> None:
    store.insert(_row("cr_1"))
    assert store.set_status(["cr_1"], states.SENDING, only_from=(states.QUEUED, "held")) == ["cr_1"]
    assert store.set_status(["cr_1"], states.SENDING, only_from=(states.QUEUED, "held")) == []
    assert store.set_status(["cr_1"], "held", reason="pane_dialog_open") == ["cr_1"]
    held = store.get("cr_1")
    assert (held["state"], held["reason"]) == (states.QUEUED, "pane_dialog_open")
    assert store.set_status(["cr_1"], "failed", reason="session_deleted", only_from=(states.QUEUED,)) == ["cr_1"]
    assert store.set_status([], states.SENDING) == []


def test_recent_gives_the_newest_rows_in_send_order(store: ChatStore) -> None:
    for n in range(5):
        store.insert(_row(f"cr_{n}"))
    store.insert({**_row("cr_other"), "session_uuid": "other"})
    assert [r["id"] for r in store.recent(SESSION, 3)] == ["cr_2", "cr_3", "cr_4"]
    assert [r["id"] for r in store.recent(SESSION, 50)] == ["cr_0", "cr_1", "cr_2", "cr_3", "cr_4"]


def test_the_second_migration_keeps_existing_rows_and_adds_the_attempt_and_post_mark_columns(folder: Path) -> None:
    folder.mkdir(parents=True)
    path = folder / "sessionchat.db"
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0] + " PRAGMA user_version = 1;")
    conn.execute("INSERT INTO chat_rows (id, session_uuid, body, state, created_at, updated_at) VALUES ('cr_old', ?, 'old body', 'submitted', 1.0, 1.0)", (SESSION,))
    conn.commit()
    conn.close()
    store = ChatStore(CplugStorage(folder, StorageSpec(db="sessionchat.db", migrations=MIGRATIONS)))
    old = store.get("cr_old")
    assert (old["body"], old["state"], old["attempts"], old["post_mark"]) == ("old body", "submitted", 0, None)
    assert store.update("cr_old", attempts=3, post_mark=42)["post_mark"] == 42


def test_one_client_id_makes_one_row_even_for_simultaneous_calls_and_after_a_restart(folder: Path) -> None:
    import threading

    spec = StorageSpec(db="sessionchat.db", migrations=MIGRATIONS)
    store = ChatStore(CplugStorage(folder, spec))
    results, gate = [], threading.Barrier(12)

    def one(n: int) -> None:
        gate.wait()
        results.append(store.insert_once({**_row(f"cr_t{n}"), "client_id": "m-1"}))

    threads = [threading.Thread(target=one, args=(n,)) for n in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(1 for _, created in results if created) == 1 and len({row["id"] for row, _ in results}) == 1
    assert len(store.for_session(SESSION)) == 1
    again, created = ChatStore(CplugStorage(folder, spec)).insert_once({**_row("cr_later"), "client_id": "m-1"})
    assert not created and again["id"] == results[0][0]["id"] and again["client_id"] == "m-1"
    assert store.insert_once(_row("cr_a"))[1] and store.insert_once(_row("cr_b"))[1]
    assert store.insert_once({**_row("cr_o"), "session_uuid": "other", "client_id": "m-1"})[1]


def test_the_client_id_migration_keeps_the_rows_an_older_file_holds(folder: Path) -> None:
    folder.mkdir(parents=True)
    conn = sqlite3.connect(folder / "sessionchat.db")
    for step in MIGRATIONS[:3]:
        conn.executescript(step)
    conn.execute("PRAGMA user_version = 3")
    conn.execute("INSERT INTO chat_rows (id, session_uuid, body, state, created_at, updated_at) VALUES ('cr_old', ?, 'kept', 'queued', 1, 1)", (SESSION,))
    conn.commit()
    conn.close()
    store = ChatStore(CplugStorage(folder, StorageSpec(db="sessionchat.db", migrations=MIGRATIONS)))
    old = store.get("cr_old")
    assert old is not None and old["body"] == "kept" and old["client_id"] is None
    assert store.insert_once({**_row("cr_new"), "client_id": "m-2"})[1] and not store.insert_once({**_row("cr_new2"), "client_id": "m-2"})[1]


def test_supersede_and_insert_is_one_transaction(store: ChatStore) -> None:
    store.insert({**_row("cr_old"), "state": states.FAILED, "reason": "x", "offer": "send_it"})
    clash = {**_row("cr_old", "again"), "replaces": "cr_old"}
    with pytest.raises(sqlite3.IntegrityError):
        store.supersede_and_insert("cr_old", (states.UNCERTAIN, states.FAILED), "sent_again", clash)
    kept = store.get("cr_old")
    assert kept is not None and (kept["state"], kept["offer"]) == (states.FAILED, "send_it")
    fresh = store.supersede_and_insert("cr_old", (states.UNCERTAIN, states.FAILED), "sent_again", {**_row("cr_new", "again"), "replaces": "cr_old"})
    assert fresh is not None and (fresh["id"], fresh["state"], fresh["replaces"]) == ("cr_new", states.QUEUED, "cr_old")
    old = store.get("cr_old")
    assert old is not None and (old["state"], old["reason"], old["offer"]) == (states.SUPERSEDED, "sent_again", None)
    assert store.supersede_and_insert("cr_old", (states.UNCERTAIN, states.FAILED), "sent_again", _row("cr_other")) is None
    assert store.get("cr_other") is None
