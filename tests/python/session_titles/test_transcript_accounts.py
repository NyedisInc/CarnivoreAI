
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from src.core.session_titles import transcript_accounts as ta


def _write(path: Path, *records: object, raw_tail: str = "") -> Path:
    path.write_text("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records) + raw_tail)
    return path


def _owner(account: str) -> dict:
    return {"type": "session-owner", "accountUuid": account, "via": "login"}


def _locator(root: Path):
    def locate(conversation: str) -> Optional[Path]:
        found = root / f"{conversation}.jsonl"
        return found if found.exists() else None
    return locate


def test_one_owner_is_a_single_account(tmp_path: Path) -> None:
    path = _write(tmp_path / "a.jsonl", _owner("A"), {"type": "bridge-session", "bridgeSessionId": "x", "ownerAccountUuid": "A"},
                  {"type": "user", "message": "session-owner is only a word here"})
    assert ta.accounts_verdict(path, _locator(tmp_path)) == ta.ACCOUNTS_SINGLE


def test_two_owners_in_one_file_are_multiple(tmp_path: Path) -> None:
    path = _write(tmp_path / "a.jsonl", _owner("A"), {"type": "user"}, _owner("B"))
    assert ta.accounts_verdict(path, _locator(tmp_path)) == ta.ACCOUNTS_MULTIPLE


def test_a_bridge_record_owner_counts(tmp_path: Path) -> None:
    path = _write(tmp_path / "a.jsonl", _owner("A"), {"type": "bridge-session", "bridgeSessionId": "x", "ownerAccountUuid": "B"})
    assert ta.accounts_verdict(path, _locator(tmp_path)) == ta.ACCOUNTS_MULTIPLE


def test_a_copy_on_another_account_is_multiple_through_its_origin(tmp_path: Path) -> None:
    _write(tmp_path / "origin.jsonl", _owner("A"))
    copy = _write(tmp_path / "copy.jsonl", _owner("B"), {"type": "attachment", "forkedFrom": {"sessionId": "origin", "messageUuid": "m"}})
    assert ta.accounts_verdict(copy, _locator(tmp_path)) == ta.ACCOUNTS_MULTIPLE


def test_a_branch_on_the_same_account_is_single(tmp_path: Path) -> None:
    _write(tmp_path / "origin.jsonl", _owner("A"))
    branch = _write(tmp_path / "branch.jsonl", _owner("A"), {"type": "attachment", "forkedFrom": {"sessionId": "origin"}})
    assert ta.accounts_verdict(branch, _locator(tmp_path)) == ta.ACCOUNTS_SINGLE


def test_a_fork_whose_origin_is_missing_is_unknown(tmp_path: Path) -> None:
    copy = _write(tmp_path / "copy.jsonl", _owner("B"), {"type": "attachment", "forkedFrom": {"sessionId": "gone"}})
    assert ta.accounts_verdict(copy, _locator(tmp_path)) == ta.ACCOUNTS_UNKNOWN


def test_a_fork_of_a_fork_follows_the_chain(tmp_path: Path) -> None:
    _write(tmp_path / "root.jsonl", _owner("A"))
    _write(tmp_path / "mid.jsonl", _owner("A"), {"type": "attachment", "forkedFrom": {"sessionId": "root"}})
    leaf = _write(tmp_path / "leaf.jsonl", _owner("B"), {"type": "attachment", "forkedFrom": {"sessionId": "mid"}})
    assert ta.accounts_verdict(leaf, _locator(tmp_path)) == ta.ACCOUNTS_MULTIPLE


def test_a_file_that_names_itself_does_not_loop(tmp_path: Path) -> None:
    path = _write(tmp_path / "self.jsonl", _owner("A"), {"type": "attachment", "forkedFrom": {"sessionId": "self"}})
    assert ta.accounts_verdict(path, _locator(tmp_path)) == ta.ACCOUNTS_SINGLE


def test_no_owner_line_unreadable_and_absent_are_unknown(tmp_path: Path) -> None:
    empty = _write(tmp_path / "e.jsonl", {"type": "user"})
    assert ta.accounts_verdict(empty, _locator(tmp_path)) == ta.ACCOUNTS_UNKNOWN
    assert ta.accounts_verdict(tmp_path / "missing.jsonl", _locator(tmp_path)) == ta.ACCOUNTS_UNKNOWN
    assert ta.accounts_verdict(None, _locator(tmp_path)) == ta.ACCOUNTS_UNKNOWN


def test_a_torn_last_line_is_skipped(tmp_path: Path) -> None:
    path = _write(tmp_path / "t.jsonl", _owner("A"), raw_tail='{"type":"session-owner","accountUuid":"B')
    assert ta.accounts_verdict(path, _locator(tmp_path)) == ta.ACCOUNTS_SINGLE
