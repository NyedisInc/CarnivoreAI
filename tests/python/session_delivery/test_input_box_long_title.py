
from __future__ import annotations

from pathlib import Path

import pytest

from src.core.attention.pane_prompt_box import is_rule_line
from src.core.session_delivery import input_box

FIXTURE: Path = Path(__file__).parent / "fixtures" / "claude_long_session_title_2_1_341.txt"


def test_an_empty_box_under_a_long_title_reads_empty_and_not_missing() -> None:
    assert input_box.box_text(FIXTURE.read_text(encoding="utf-8")) == ""


def test_typed_text_under_a_long_title_is_read() -> None:
    top = "── " + "a very long session name " * 4 + "─"
    assert input_box.box_text("\n".join(["done", top, "❯\u00a0my draft", "─" * 100, "  footer"])) == "my draft"


@pytest.mark.parametrize("line", ["─ " + "n" * 60 + " ─", "─" * 21 + " crosstalk from @Someone (claude / model unknown) (Branch) ─"])
def test_a_rule_that_is_mostly_name_is_a_rule(line: str) -> None:
    assert is_rule_line(line)


@pytest.mark.parametrize("line", ["", "plain words", "❯ ─ typed", "a ─ b ─", "─ only a leading glyph and words", "│ cell ─ cell │"])
def test_ordinary_text_is_not_a_rule(line: str) -> None:
    assert not is_rule_line(line)
