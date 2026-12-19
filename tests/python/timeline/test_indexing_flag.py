
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from src.core.timeline import index, paging, reading
from tests.python.timeline.t14x_support import CONV
from tests.python.timeline.test_t14x_thread_ids import Rig


def _file(tmp_path: Path, lines: int) -> str:
    path = tmp_path / f"{CONV}.jsonl"
    path.write_bytes(b"".join(json.dumps({"type": "summary", "summary": f"s{n}"}).encode() + b"\n" for n in range(lines)))
    return str(path)


def _indexing(tmp_path: Path, lines: int, indexed_to: Optional[int]) -> Optional[dict]:
    rig = Rig(tmp_path)
    real = _file(tmp_path, lines)
    size = Path(real).stat().st_size
    index.advance(rig.conn, rig.file_id, size if indexed_to is None else indexed_to, None)
    rig.conn.commit()
    return paging.backward(tmp_path, real, CONV, "claude", None, None)["indexing"]


def test_a_conversation_the_index_fully_covers_never_reports_indexing(tmp_path: Path) -> None:
    assert _indexing(tmp_path, 3, None) is None


def test_a_window_that_starts_at_the_first_byte_never_reports_indexing(tmp_path: Path) -> None:
    assert _indexing(tmp_path, 40, 10) is None


def test_a_window_that_does_not_reach_the_first_byte_still_reports_the_percent(tmp_path: Path) -> None:
    lines = reading.TAIL_WINDOW_BYTES // 30 + 500
    got = _indexing(tmp_path, lines, 10)
    assert got is not None and got["pct"] < 100
