
from __future__ import annotations

from typing import Any, Iterator, List, Tuple

import pytest

from src.core.timeline import steps
from src.core.timeline import step_text
from tests.python.timeline.steps_support import leaks, make_token, tu

TOKEN = make_token(11)
PLAIN = "Xk29fLq8Zt71mVb4Rw6PcN0sYh3GdJ5e"
SEPARATORS = ["\n", "\r\n", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85"]


def _target(name: str, tool_input: Any, relative: bool = False) -> Any:
    call = steps.Call("", None, "c", tu("c", name, **tool_input), {}, 0)
    return steps._summary(call, "/work", relative)


def _recipient_cases() -> Iterator[Tuple[str, Any]]:
    for pre in range(0, 81):
        yield f"peer-{pre}", ("SendMessage", {"to": ["p" * pre + TOKEN], "message": "m"})
        yield f"peer-string-{pre}", ("SendMessage", {"to": "p" * pre + TOKEN, "message": "m"})


def _line_cases() -> Iterator[Tuple[str, Any]]:
    for k in range(1, len(TOKEN)):
        for sep in SEPARATORS:
            yield f"cmd-{k}-{ord(sep[0])}", ("Bash", {"command": "echo " + TOKEN[:k] + sep + TOKEN[k:]})
    for k in range(1, len(TOKEN), 3):
        yield f"desc-{k}", ("Agent", {"description": TOKEN[:k] + "\n" + TOKEN[k:], "prompt": "p"})
        yield f"title-{k}", ("mcp__carnivore__task_manager_add", {"title": TOKEN[:k] + "\n" + TOKEN[k:]})
        yield f"question-{k}", ("AskUserQuestion", {"questions": [{"question": TOKEN[:k] + "\n" + TOKEN[k:]}]})


def _line_edge_cases() -> Iterator[Tuple[str, Any]]:
    for pre in range(120, 175):
        yield f"edge160-{pre}", ("Bash", {"command": "e" * pre + " " + TOKEN})


def _path_cases() -> Iterator[Tuple[str, Any]]:
    for depth in range(0, 4):
        yield f"file-{depth}", ("Read", {"file_path": "/work" + "/d" * depth + "/" + TOKEN})
    for pre in range(0, 60, 4):
        yield f"hook-{pre}", ("Read", {"file_path": "/x" * (pre // 8) + "/https:/hooks.slack.com/services/T0/B0/" + PLAIN[:24]})
        yield f"url-{pre}", ("WebFetch", {"url": "https://" + "h" * pre + ".com/" + TOKEN})
    yield "url-userinfo", ("WebFetch", {"url": "https://bob:" + TOKEN + "@[your-domain]/x"})


def _name_cases() -> Iterator[Tuple[str, Any]]:
    for pre in range(0, 130, 5):
        yield f"toolname-{pre}", ("mcp__x__" + "n" * pre + TOKEN, {"a": 1})


def _all_target_cases() -> List[Tuple[str, Any]]:
    return [*_recipient_cases(), *_line_cases(), *_line_edge_cases(), *_path_cases(), *_name_cases()]


@pytest.mark.parametrize("case", _all_target_cases(), ids=lambda c: c[0])
@pytest.mark.parametrize("relative", [False, True])
def test_no_target_or_name_shows_8_characters_of_a_credential_at_any_cut_point(case: Tuple[str, Any], relative: bool) -> None:
    _id, (name, tool_input) = case
    secret = PLAIN[:24] if _id.startswith("hook") else TOKEN
    assert not leaks(_target(name, tool_input, relative), secret)


def test_no_input_shows_8_characters_of_a_credential_in_a_field_name_at_any_cut_point() -> None:
    for pre in range(0, 80):
        shown = step_text.compact_input({"k" * pre + TOKEN: "v", "z" * pre + "_api_key": PLAIN})[0]
        assert not leaks(shown, TOKEN) and not leaks(shown, PLAIN), pre
    for pre in range(40, 90):
        shown = step_text.compact_input({"x" * pre + "_signing_secret": PLAIN})[0]
        assert not leaks(shown, PLAIN), pre


def test_no_result_or_input_value_shows_8_characters_of_a_credential_at_the_edges() -> None:
    cap = step_text.MAX_STEP_CHARS
    for pre in [*range(cap - 60, cap + 5), *range(0, 12)]:
        for text in ("a" * pre + TOKEN + " tail", "a" * 5 + "\x1b[31m" * pre + TOKEN + " tail"):
            assert not leaks(step_text.result_text(text)[0], TOKEN), pre
            assert not leaks(step_text.compact_input({"command": text})[0], TOKEN), pre


def test_a_credential_straddling_the_ansi_window_edge_is_starred() -> None:
    edge = step_text.MAX_STEP_CHARS + 16 * 1024
    for shift in range(-60, 8):
        text = "a" * 100 + "\x1b[31m" * ((edge - 100 - 20 + shift) // 5) + TOKEN + " tail"
        assert not leaks(step_text.result_text(text)[0], TOKEN), shift
