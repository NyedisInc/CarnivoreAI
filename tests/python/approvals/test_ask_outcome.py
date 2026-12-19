
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Optional

import pytest

from src.core.approvals.ask_outcome import outcome_in_lines, read_outcome, transcript_confirm

TAKEN_SINGLE = 'The user answered: "Should I delete the old backups now?"="maybe later". Read the answers carefully.'
TAKEN_MULTI = 'Your questions have been answered: "Which toppings do you want?"="Nuts". You can now continue with these answers in mind.'
REJECTED = "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it was a file edit, the new_string was NOT written to the file)."


def result(tool_use_id: str, content: object, is_error: bool = False) -> bytes:
    block = {"type": "tool_result", "content": content, "tool_use_id": tool_use_id}
    if is_error:
        block["is_error"] = True
    return json.dumps({"type": "user", "message": {"content": [block]}}).encode()


@pytest.mark.parametrize("text, expected", [(TAKEN_SINGLE, True), (TAKEN_MULTI, True), (REJECTED, False)])
def test_the_measured_texts(text: str, expected: bool) -> None:
    assert outcome_in_lines([result("t1", text, is_error=text is REJECTED)], "t1") is expected


def test_no_result_for_the_id_is_unknown_and_other_ids_do_not_count() -> None:
    assert outcome_in_lines([], "t1") is None
    assert outcome_in_lines([result("t2", TAKEN_SINGLE)], "t1") is None
    assert outcome_in_lines([b"not json t1", result("t1", [{"type": "text", "text": TAKEN_MULTI}])], "t1") is True


def test_the_confirm_polls_until_the_proof_is_written(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_bytes(b"")

    async def scenario() -> tuple:
        confirm = transcript_confirm(lambda: path, wait=2.0)

        async def write_later() -> None:
            await asyncio.sleep(0.4)
            path.write_bytes(result("t1", TAKEN_MULTI) + b"\n")

        writer = asyncio.create_task(write_later())
        found: Optional[bool] = await confirm("t1")
        await writer
        missing: Optional[bool] = await transcript_confirm(lambda: path, wait=0.3)("other")
        return found, missing

    assert asyncio.run(scenario()) == (True, None)
    assert read_outcome(tmp_path / "absent.jsonl", "t1") is None
