
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.timeline import routes as timeline_routes
from src.core.timeline import resolve, step_scan, steps
from tests.python.timeline.exposure_helpers import append
from tests.python.timeline.steps_support import SECRET, answer, calls, step_ids, tu


def _url(path: str, session: str = "ses_1") -> str:
    return f"/api/v1/sessions/{session}/timeline/{path}"


def _detail(client: Any, event_id: str) -> Any:
    return client.get(_url(f"steps/{event_id}")).json()


def test_a_credential_across_the_cut_is_starred_never_half_shown(api) -> None:
    client, main = api
    text = "x" * (steps.step_text.MAX_STEP_CHARS - 20) + SECRET + " tail"
    append(main, [calls(1, tu("c1", "Bash", command="ls")), answer(2, "c1", text)])
    shown = _detail(client, step_ids(client, _url)["c1"])["result"]
    assert "ghp_" not in shown["text"] and shown["text"].endswith("*" * 20) and shown["truncated"] is True


def test_color_codes_are_stripped_from_a_result_and_an_input(api) -> None:
    client, main = api
    append(main, [calls(1, tu("c1", "Bash", command="\x1b[31mls\x1b[0m")), answer(2, "c1", "\x1b[1;32mgreen\x1b[0m done")])
    got = _detail(client, step_ids(client, _url)["c1"])
    assert got["result"]["text"] == "green done" and got["input"]["command"] == "ls" and got["target"] == "ls"


def test_a_result_past_the_scan_limit_is_unknown_and_one_before_it_is_found(api, monkeypatch) -> None:
    client, main = api
    append(main, [calls(1, tu("l1", "Bash", command="ls"), tu("l2", "Bash", command="pwd"))])
    append(main, [answer(3, "l2", "near")])
    append(main, [{"type": "attachment", "padding": "p" * 5000}, answer(4, "l1", "far")])
    ids = step_ids(client, _url)
    monkeypatch.setattr(step_scan, "MAX_FORWARD_BYTES", 2000)
    assert _detail(client, ids["l1"])["state"] == "unknown"
    assert _detail(client, ids["l2"])["result"]["text"] == "near"


def test_an_oversize_result_line_is_never_parsed_and_is_not_a_success(api, monkeypatch) -> None:
    client, main = api
    monkeypatch.setattr(step_scan, "MAX_RESULT_LINE_BYTES", 4096)
    append(main, [calls(1, tu("o1", "Bash", command="cat big")), answer(2, "o1", "R" * 20000)])
    got = _detail(client, step_ids(client, _url)["o1"])
    assert got["state"] == "unknown" and got["result"]["chars"] is None and got["result"]["text"] == ""


def test_a_call_line_over_the_read_budget_is_too_large(api, monkeypatch) -> None:
    client, main = api
    append(main, [calls(1, tu("t1", "Write", file_path="/a", content="c" * 3000)), answer(2, "t1")])
    event_id = step_ids(client, _url)["t1"]
    monkeypatch.setattr(steps, "MAX_LINE_BYTES", 1000)
    assert _detail(client, event_id) == {**_detail(client, event_id), "available": False, "reason": "too_large"}
    listed = client.get(_url("steps"), params={"ids": event_id}).json()["steps"][0]
    assert listed == {"id": event_id, "available": False, "reason": "too_large"}


def test_the_route_asks_the_switch_before_it_resolves_anything(api, switch, monkeypatch) -> None:
    client, _main = api
    seen = []
    real = resolve.resolve

    async def spy(manager: Any, key: str, listing: Any = None) -> Any:
        seen.append(key)
        return await real(manager, key, listing)

    monkeypatch.setattr(resolve, "resolve", spy)
    switch.on = False
    assert client.get(_url("steps"), params={"ids": "a"}).status_code == 409
    assert client.get(_url("steps/a")).status_code == 409
    assert seen == []


@pytest.fixture
def bare_client(api, monkeypatch) -> TestClient:
    seen: list = []
    real = resolve.resolve

    async def spy(manager: Any, key: str, listing: Any = None) -> Any:
        seen.append(key)
        return await real(manager, key, listing)

    monkeypatch.setattr(resolve, "resolve", spy)
    app = FastAPI()
    app.include_router(timeline_routes.router, prefix="/api/v1")
    app.state.session_manager = SimpleNamespace()
    client = TestClient(app)
    client.resolved = seen  # type: ignore[attr-defined]
    return client


@pytest.mark.parametrize("path", ["steps?ids=a", "steps/a"])
def test_both_step_routes_need_a_login(bare_client, path: str) -> None:
    got = bare_client.get(_url(path))
    assert got.status_code == 401 and bare_client.resolved == []
    assert bare_client.get(_url(path), headers={"Authorization": "Bearer not-a-token"}).status_code == 401


@pytest.mark.parametrize("path", ["steps?ids=a", "steps/a"])
def test_a_paired_computers_session_is_refused_before_anything_is_read(api, monkeypatch, path: str) -> None:
    client, _main = api
    seen: list = []
    real = resolve.resolve

    async def spy(manager: Any, key: str, listing: Any = None) -> Any:
        seen.append(key)
        return await real(manager, key, listing)

    monkeypatch.setattr(resolve, "resolve", spy)
    got = client.get(_url(path, "remote:peer-alpha:carnivore_api"))
    assert got.status_code == 409 and got.json()["detail"]["code"] == "remote_host" and seen == []
