
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src.core import claude_title_sync_apply as apply_mod
from src.core.claude_title_sync import TITLE_APPLIED
from src.core.claude_title_sync_apply import sync_claude_title
from tests.test_claude_title_sync_apply import (  # noqa: F401
    ROW_CREATED_MS,
    TMUX_NAME,
    UUID,
    _FakeManager,
    _isolated_claude_registry,
    _read,
    _row,
    db,
)

NAME = "Agent - Personal Assistant"

FALLBACK = "Branched session (Branch)"

STARTED_MS = ROW_CREATED_MS + 1_800


@pytest.fixture
def branch_transcript(tmp_path, monkeypatch):
    apply_mod._TRANSCRIPT_PATHS.clear()
    target = tmp_path / "branch.jsonl"

    def _write(*titles: str, derived_from: bool = False) -> str:
        lines = []
        if derived_from:
            lines.append({"type": "derived-from", "v": 1, "sessionId": UUID, "sessions": [
                {"type": "claude_code_session", "id": "82aabe7b", "via": "resume"},
                {"type": "claude_code_session", "id": "82aabe7b", "via": "compact"},
                {"type": "claude_code_session", "id": "82aabe7b", "via": "branch"},
            ]})
        lines.extend({"type": "custom-title", "customTitle": t, "sessionId": UUID} for t in titles)
        target.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
        monkeypatch.setattr(apply_mod, "_transcript_path_for", lambda uuid, working_dir: str(target))
        return str(target)

    yield _write
    apply_mod._TRANSCRIPT_PATHS.clear()


def _switch_registry(directory: Path, *, name: str, name_after_switch_ms: int) -> None:
    switched = STARTED_MS + 11_213
    pid = os.getpid()
    (directory / f"{pid}.json").write_text(json.dumps({
        "pid": pid, "sessionId": UUID, "cwd": "/tmp/project",
        "startedAt": STARTED_MS, "status": "idle",
        "tmux": f"{TMUX_NAME}:@1.%1", "version": "2.1.340",
        "name": name, "nameSource": "user",
        "nameSince": switched + name_after_switch_ms, "sessionSince": switched,
    }), encoding="utf-8")


def test_the_incident_registry_says_the_switch_named_it(db, branch_transcript, _isolated_claude_registry):
    _switch_registry(_isolated_claude_registry, name=FALLBACK, name_after_switch_ms=3)
    row_id = _row(db, title=NAME, claude_title=NAME)
    branch_transcript(FALLBACK)

    result = sync_claude_title(_FakeManager(db), "ses_test")

    assert result.action != TITLE_APPLIED
    assert result.broadcast_title is None
    assert _read(db, row_id) == (NAME, FALLBACK)


def test_a_fresh_branch_record_in_the_window_keeps_the_name(db, branch_transcript):
    row_id = _row(db, title=NAME, claude_title=NAME)
    branch_transcript(FALLBACK, derived_from=True)

    result = sync_claude_title(_FakeManager(db), "ses_test")

    assert result.broadcast_title is None
    assert _read(db, row_id) == (NAME, FALLBACK)


@pytest.mark.parametrize("suffix", [" (Branch)", " (Branch 2)", " (Branch 17)"])
def test_a_branch_title_derived_from_the_name_keeps_it(db, branch_transcript, suffix):
    row_id = _row(db, title=NAME, claude_title=NAME)
    branch_transcript(NAME + suffix)

    result = sync_claude_title(_FakeManager(db), "ses_test")

    assert result.broadcast_title is None
    assert _read(db, row_id) == (NAME, NAME + suffix)


def test_the_kept_name_does_not_heal_back_on_the_next_pass(db, branch_transcript, _isolated_claude_registry):
    _switch_registry(_isolated_claude_registry, name=FALLBACK, name_after_switch_ms=3)
    row_id = _row(db, title=NAME, claude_title=FALLBACK)
    branch_transcript(FALLBACK)

    first = sync_claude_title(_FakeManager(db), "ses_test")
    second = sync_claude_title(_FakeManager(db), "ses_test")

    assert first.broadcast_title is None and second.broadcast_title is None
    assert _read(db, row_id) == (NAME, FALLBACK)


def test_a_later_rename_in_the_branch_still_wins(db, branch_transcript, _isolated_claude_registry):
    _switch_registry(_isolated_claude_registry, name="Inbox Triage", name_after_switch_ms=95_000)
    row_id = _row(db, title=NAME, claude_title=FALLBACK)
    branch_transcript(FALLBACK, "Inbox Triage", derived_from=True)

    result = sync_claude_title(_FakeManager(db), "ses_test")

    assert result.action == TITLE_APPLIED
    assert result.broadcast_title == "Inbox Triage"
    assert _read(db, row_id) == ("Inbox Triage", "Inbox Triage")


def test_a_row_with_no_name_takes_the_branch_title_as_before(db, branch_transcript):
    row_id = _row(db, title=None, claude_title=NAME)
    branch_transcript(FALLBACK, derived_from=True)

    result = sync_claude_title(_FakeManager(db), "ses_test")

    assert result.action == TITLE_APPLIED
    assert _read(db, row_id) == (FALLBACK, FALLBACK)


def test_a_bare_suffix_with_no_signal_is_treated_as_before(db, branch_transcript):
    row_id = _row(db, title=NAME, claude_title=NAME)
    branch_transcript(FALLBACK)

    result = sync_claude_title(_FakeManager(db), "ses_test")

    assert result.action == TITLE_APPLIED
    assert _read(db, row_id) == (FALLBACK, FALLBACK)
