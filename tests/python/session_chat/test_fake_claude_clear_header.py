
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from src.core.claude_transcript_correlate import slugify_project_dir
from src.core.session_conversation_rebind import _derived_from_ids

STAND_IN = Path(__file__).resolve().parents[3] / "scripts" / "chat_e2e" / "fake_claude.py"
OLD, NEW = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
WORKING_DIR = "/work/chat-e2e"


def _stand_in():
    spec = importlib.util.spec_from_file_location("fake_claude_under_test", STAND_IN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_cleared_conversation_names_the_old_one_where_the_app_reads_it(tmp_path: Path) -> None:
    project = tmp_path / slugify_project_dir(WORKING_DIR)
    project.mkdir(parents=True)
    path = project / f"{NEW}.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in _stand_in().derived_from_header(NEW, OLD)), encoding="utf-8")
    assert _derived_from_ids(NEW, WORKING_DIR, tmp_path) == frozenset({OLD})
    assert _derived_from_ids(OLD, WORKING_DIR, tmp_path) == frozenset()


def test_the_header_is_the_real_shape() -> None:
    mode, derived = _stand_in().derived_from_header(NEW, OLD)
    assert mode == {"type": "mode", "mode": "normal"}
    assert derived == {"type": "derived-from", "v": 1, "sessionId": NEW, "sessions": [{"type": "claude_code_session", "id": OLD, "via": "clear"}]}
