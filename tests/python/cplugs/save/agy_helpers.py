
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import List, Tuple

import pytest

from src.plugins.save import capture_hook
from src.plugins.save.vault import agy_digest, agy_ingest, agy_restore, follow, health, points, restore, units
from src.plugins.save.vault import constants as K
from src.plugins.save.vault.identity import Identity
from src.plugins.save.vault.manifest import HOME_AGY, FileEntry, Manifest
from src.plugins.save.vault.units import Sources
from src.plugins.sdk import save_triggers, vault_agy
from src.plugins.sdk.blob_codec import Throttle
from tests.python.cplugs.save.vault_helpers import CONV, World, jsonl

AGY_ID = "547ee33e-2605-466d-a37e-10594ff9b4d3"
OTHER_ID = "08b90c11-a1f0-4a67-bfd0-73c99ec89157"
PROMPT = "reply with the word ok"
LOGS = ".system_generated/logs"


def transcript_lines(prompt: str = PROMPT) -> bytes:
    user = {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-15T22:08:58Z",
            "content": f"<USER_REQUEST>\n{prompt}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>time</ADDITIONAL_METADATA>"}
    model = {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-15T22:09:00Z", "content": "ok"}
    return b"".join(json.dumps(r).encode() + b"\n" for r in (user, model))


class Agy:

    def __init__(self, world: World, tmp_path: Path) -> None:
        self.world = world
        self.home = tmp_path / "agy-home"
        self.sources = Sources((world.projects,), world.codex, world.state, (), self.home)
        self.live: List[sqlite3.Connection] = []
        for name, body in (("settings.json", '{"token": "never"}'), ("history.jsonl", '{"display": "x"}\n'), ("installation_id", "abc"),
                           ("config/mcp_config.json", "{}")):
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)

    def conversation(self, conv: str = AGY_ID, rows: int = 3) -> Tuple[Path, Path]:
        brain = self.home / "brain" / conv
        logs = brain / LOGS
        (logs / "chunks" / "transcript").mkdir(parents=True, exist_ok=True)
        (brain / "scratch").mkdir(exist_ok=True)
        (logs / "transcript.jsonl").write_bytes(transcript_lines())
        (logs / "transcript_full.jsonl").write_bytes(transcript_lines())
        (logs / "chunks" / "transcript" / "00000000.jsonl").write_bytes(transcript_lines())
        (brain / "scratch" / "notes.md").write_text("a note")
        db = self.home / "conversations" / f"{conv}.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db, isolation_level=None)
        os.chmod(db, 0o600)
        conn.execute("pragma journal_mode=wal")
        conn.execute("pragma wal_autocheckpoint=0")
        conn.execute("create table steps (n integer, body text)")
        self.live.append(conn)
        self.add_rows(conv, rows)
        return logs / "transcript.jsonl", db

    def add_rows(self, conv: str, count: int) -> None:
        conn = next(c for c in self.live if c.execute("pragma database_list").fetchone()[2].endswith(f"{conv}.db"))
        for i in range(count):
            conn.execute("insert into steps values (?, ?)", (i, os.urandom(32).hex()))

    def plan(self, conv: str = AGY_ID):
        return units.Scanner(self.sources).plan_agy(conv)

    def close(self) -> None:
        for conn in self.live:
            conn.close()


@pytest.fixture
def agy(tmp_path):
    world = World(tmp_path)
    home = Agy(world, tmp_path)
    yield home
    home.close()


def rows_in(db: Path) -> int:
    conn = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    try:
        return conn.execute("select count(*) from steps").fetchone()[0]
    finally:
        conn.close()


def rows_in_main_file_only(db: Path) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "raw.db"
        shutil.copyfile(db, copy)
        try:
            return rows_in(copy)
        except sqlite3.Error:
            return 0


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def captured(agy, rows: int = 3):
    _t, db = agy.conversation(rows=rows)
    agy.world.vault.capture(agy.plan(), Identity(), "kill")
    return agy.world.vault.manifests.newest(AGY_ID), db


def tree(home: Path) -> List[str]:
    return sorted(str(p.relative_to(home)) for p in home.rglob("*")) if home.exists() else []
