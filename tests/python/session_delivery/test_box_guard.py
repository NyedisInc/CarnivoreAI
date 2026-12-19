
from pathlib import Path

from src.core.session_delivery import box_guard

FIXTURES = Path(__file__).parent / "fixtures"
BODY = "/rename ZZ Rename Box With A Long Name To See The Wrap"


def _screen(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode("utf-8", "replace")


def test_the_real_box_with_only_the_pasted_text_is_the_body():
    assert box_guard.classify_box(_screen("claude_2_1_341_rename_box_e.txt"), BODY) == box_guard.BOX_BODY


def test_the_real_box_with_anything_else_is_a_mismatch():
    screen = _screen("claude_2_1_341_rename_box_e.txt")
    assert box_guard.classify_box(screen, BODY + " please") == box_guard.BOX_OTHER
    assert box_guard.classify_box(screen.replace("The Wrap", "The WrapX"), BODY) == box_guard.BOX_OTHER
    assert box_guard.classify_box(screen.replace("ZZ Rename", "ZZ Other"), BODY) == box_guard.BOX_OTHER


def test_the_real_box_emptied_or_unread():
    screen = _screen("claude_2_1_341_rename_box_e.txt")
    emptied = screen.replace("/rename\x1b[39m ZZ Rename Box With A Long Name To See The Wrap", "")
    assert emptied != screen and box_guard.classify_box(emptied, BODY) == box_guard.BOX_EMPTY
    assert box_guard.classify_box(None, BODY) == box_guard.BOX_UNREAD
