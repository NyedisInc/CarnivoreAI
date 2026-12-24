
from __future__ import annotations

from src.plugins.taskmanager import completed_view, lifecycle


def _wire(status: str) -> dict:
    return {"id": 2912, "list": "18", "state": "done", "status": status, "section": status, "group": None, "position": 1, "revision": 4,
            "kind": "", "number": None, "text": "the task", "note": "", "thread": [{"kind": "question"}]}


def test_a_checked_task_with_an_open_question_is_not_hidden() -> None:
    asking, settled = _wire(lifecycle.QUESTION), _wire(lifecycle.DONE)
    out = completed_view.apply_items([asking, settled])
    assert out[0] == asking
    assert out[1].get("placeholder") is True
