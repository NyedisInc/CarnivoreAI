
from __future__ import annotations

from types import SimpleNamespace
from typing import Iterator

import httpx
import pytest
from fastapi import FastAPI

from src.plugins.taskmanager import question_toasts, routes, routes_common, service

ITEM_ID, MESSAGE_ID, TOAST_ID = 2871, 9001, "t_9"


class _Store:

    def items_by_id(self, ids: list[int]) -> dict[int, dict[str, object]]:
        return {i: {"list": "mine"} for i in ids if i == ITEM_ID}


@pytest.fixture()
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    monkeypatch.setattr(service, "store", lambda ctx: _Store())
    application = FastAPI()
    application.include_router(routes.router, prefix="/api/v1")
    for dep in routes.router.dependencies:
        application.dependency_overrides[dep.dependency] = lambda: None
    application.dependency_overrides[routes_common.Ctx.dependency] = lambda: SimpleNamespace()
    question_toasts.forget_all()
    question_toasts.remember(ITEM_ID, MESSAGE_ID, SimpleNamespace(toast_id=TOAST_ID))
    yield application
    question_toasts.forget_all()


async def _get(application: FastAPI, toast_id: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        return await client.get(f"/api/v1/cplugs/taskmanager/question-toasts/{toast_id}")


@pytest.mark.asyncio
async def test_known_toast_answers_list_item_and_message(app: FastAPI) -> None:
    response = await _get(app, TOAST_ID)
    assert response.status_code == 200
    assert response.json() == {"list": "mine", "item": ITEM_ID, "message": MESSAGE_ID}


@pytest.mark.asyncio
async def test_unknown_toast_is_404(app: FastAPI) -> None:
    response = await _get(app, "t_nope")
    assert response.status_code == 404
    assert "task_manager_not_found" in response.text
