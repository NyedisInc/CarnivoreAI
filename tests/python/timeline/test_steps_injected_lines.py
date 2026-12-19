
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from tests.python.timeline.exposure_helpers import append
from tests.python.timeline.fold_fixtures import esc
from tests.python.timeline.fold_fixtures import user as fold_user
from tests.python.timeline.steps_support import calls, step_ids, tu


def _url(path: str) -> str:
    return f"/api/v1/sessions/ses_1/timeline/{path}"


def _cases() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "task notification": [fold_user(3, "<task-notification>done</task-notification>", origin={"kind": "task-notification"})],
        "old task notification": [fold_user(3, "<task-notification>done</task-notification>", version="2.1.90")],
        "bash input": [fold_user(3, "<bash-input>ls</bash-input>")],
        "bash stdout": [fold_user(3, "<bash-stdout>x</bash-stdout><bash-stderr></bash-stderr>")],
        "system reminder": [fold_user(3, [{"type": "text", "text": "<system-reminder>be brief</system-reminder>"}])],
        "system prompt source": [fold_user(3, "wake up", promptSource="system")],
    }


@pytest.mark.parametrize("case", list(_cases()))
def test_a_harness_injected_user_line_does_not_make_a_running_call_interrupted(api, case: str) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), *_cases()[case]])
    body = client.get(_url(f"steps/{step_ids(client, _url)['s1']}")).json()
    listed = client.get(_url("steps"), params={"ids": step_ids(client, _url)["s1"]}).json()["steps"][0]
    assert body["state"] == "running" and listed["state"] == "running"


@pytest.mark.parametrize("records", [
    [fold_user(3, "a new question")],
    [fold_user(3, "hello from a peer", isMeta=True, origin={"kind": "peer"})],
    [esc(3, tool=True)],
])
def test_a_typed_prompt_a_delivery_and_an_interrupt_still_move_on(api, records) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), *records])
    assert client.get(_url(f"steps/{step_ids(client, _url)['s1']}")).json()["state"] == "interrupted"


_SLASH = "<command-message>deploy is running</command-message>\n<command-name>/deploy</command-name>"


def test_a_custom_slash_command_the_record_says_a_human_wrote_moves_on(api) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), fold_user(3, _SLASH, origin={"kind": "human"})])
    assert client.get(_url(f"steps/{step_ids(client, _url)['s1']}")).json()["state"] == "interrupted"


def test_a_slash_command_line_with_no_human_marker_still_does_not_move_on(api) -> None:
    client, main = api
    append(main, [calls(1, tu("s1", "Bash", command="sleep 9")), fold_user(3, _SLASH)])
    assert client.get(_url(f"steps/{step_ids(client, _url)['s1']}")).json()["state"] == "running"
