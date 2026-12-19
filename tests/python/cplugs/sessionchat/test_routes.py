
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from src.core.session_chat.ports import ChatRefused
from src.plugins.sdk.session_chat import DEFAULT_ROW_LIMIT
from src.plugins.sessionchat import routes


class StandIn:

    def __init__(self, outcome: Any) -> None:
        self.outcome, self.calls, self.kicks = outcome, [], []

    async def _answer(self, name: str, *args: Any) -> Any:
        self.calls.append((name, *args))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    async def rows(self, key: str, limit: int, *, kick: bool = True) -> Any:
        self.kicks.append(kick)
        rows = await self._answer("rows", key, limit)
        return [rows]

    async def send(self, key: str, text: str, client_id: Any = None) -> Any:
        return await self._answer("send", key, text, client_id)

    async def leave_it(self, row: str) -> Any:
        return await self._answer("leave_it", row)

    async def send_it(self, row: str) -> Any:
        return await self._answer("send_it", row)

    async def send_again(self, row: str) -> Any:
        return await self._answer("send_again", row)

    async def send_now(self, row: str) -> Any:
        return await self._answer("send_now", row)

    async def drop(self, row: str) -> Any:
        return await self._answer("drop", row)


def _request(service: StandIn) -> Any:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**{routes.APP_ATTR: service})))


ROW = {"id": "cr_1", "session_uuid": "u", "body": "hi", "state": "queued", "reason": None, "offer": None, "stop_kind": None,
       "bound_event": None, "replaces": None, "created_at": 1.0, "updated_at": 1.0, "after": 5, "conv": "c"}


def test_every_route_answers_the_public_row_shape_and_never_the_matcher_columns() -> None:
    service = StandIn(ROW)
    request, ctx = _request(service), SimpleNamespace()
    listed = asyncio.run(routes.list_rows(request, "ses_1", ctx=ctx))
    sent = asyncio.run(routes.send(request, "ses_1", routes.SendBody(text="hi"), ctx))
    for answer in (listed["rows"][0], sent, asyncio.run(routes.leave_it(request, "cr_1", ctx)),
                   asyncio.run(routes.send_it(request, "cr_1", ctx)), asyncio.run(routes.send_again(request, "cr_1", ctx)),
                   asyncio.run(routes.send_now(request, "cr_1", ctx)), asyncio.run(routes.drop(request, "cr_1", ctx))):
        assert answer["id"] == "cr_1" and "after" not in answer and "conv" not in answer
    assert [c[0] for c in service.calls] == ["rows", "send", "leave_it", "send_it", "send_again", "send_now", "drop"] and service.calls[1] == ("send", "ses_1", "hi", None)
    assert service.calls[0] == ("rows", "ses_1", DEFAULT_ROW_LIMIT)


def test_the_read_passes_its_limit_through() -> None:
    service = StandIn(ROW)
    asyncio.run(routes.list_rows(_request(service), "ses_1", 7, ctx=SimpleNamespace()))
    assert service.calls == [("rows", "ses_1", 7)]


def test_a_peek_read_starts_nothing_so_looking_at_an_asleep_session_never_wakes_it() -> None:
    service = StandIn(ROW)
    asyncio.run(routes.list_rows(_request(service), "ses_1", 7, peek=True, ctx=SimpleNamespace()))
    asyncio.run(routes.list_rows(_request(service), "ses_1", 7, ctx=SimpleNamespace()))
    assert service.kicks == [False, True]


@pytest.mark.parametrize("call", ["list", "send", "leave", "send_it", "again", "now", "drop"])
def test_a_refusal_becomes_code_and_a_catalog_key_with_the_status_the_route_maps(call: str) -> None:
    request, ctx = _request(StandIn(ChatRefused("command_not_supported", "use the terminal for commands"))), SimpleNamespace()
    runs = {"list": lambda: routes.list_rows(request, "s", ctx=ctx), "send": lambda: routes.send(request, "s", routes.SendBody(text="/x"), ctx),
            "leave": lambda: routes.leave_it(request, "r", ctx), "send_it": lambda: routes.send_it(request, "r", ctx),
            "again": lambda: routes.send_again(request, "r", ctx), "now": lambda: routes.send_now(request, "r", ctx),
            "drop": lambda: routes.drop(request, "r", ctx)}
    with pytest.raises(HTTPException) as raised:
        asyncio.run(runs[call]())
    assert raised.value.status_code == 422 and raised.value.detail == {"code": "command_not_supported", "detail": "api.error.command_not_supported"}


@pytest.mark.parametrize("code,status", [("session_not_found", 404), ("row_not_found", 404), ("body_too_large", 422), ("command_not_supported", 422), ("client_id_invalid", 422),
                                         ("chat_off", 409), ("box_unknown", 409), ("send_it_unavailable", 409), ("being_sent", 409), ("not_waiting", 409), ("row_dropped", 409)])
def test_the_route_maps_a_code_to_its_status(code: str, status: int) -> None:
    assert routes.status_of(code) == status


def test_the_body_is_bounded_and_not_empty() -> None:
    for text in ("", "x" * (routes.MAX_TEXT_CHARS + 1)):
        with pytest.raises(ValueError):
            routes.SendBody(text=text)


def test_the_client_id_reaches_the_service_and_a_bad_one_is_a_422_refusal_in_the_usual_shape() -> None:
    service = StandIn(ROW)
    asyncio.run(routes.send(_request(service), "ses_1", routes.SendBody(text="hi", client_id="m-1_A"), SimpleNamespace()))
    assert service.calls == [("send", "ses_1", "hi", "m-1_A")]
    refused = StandIn(ChatRefused("client_id_invalid", "bad"))
    with pytest.raises(HTTPException) as raised:
        asyncio.run(routes.send(_request(refused), "ses_1", routes.SendBody(text="hi", client_id="x" * 65), SimpleNamespace()))
    assert raised.value.status_code == 422 and raised.value.detail == {"code": "client_id_invalid", "detail": "api.error.client_id_invalid"}
