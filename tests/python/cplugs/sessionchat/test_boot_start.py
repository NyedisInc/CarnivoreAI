
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI

from src.plugins.host import runtime, state as owner_state
from src.plugins.sessionchat import CPLUG, routes


def _host(tmp_path: Path, *, on: bool) -> tuple[FastAPI, runtime.Host]:
    app = FastAPI()
    host = runtime.install(app, tmp_path)
    host.publish = lambda *_a, **_k: None
    if on:
        owner_state.update(tmp_path, CPLUG.manifest, None, lambda s: replace(s, enabled=True))
    return app, host


def _stop(app: FastAPI) -> None:
    service = getattr(app.state, routes.APP_ATTR, None)
    if service is not None and service._unsubscribe is not None:
        service._unsubscribe()


def test_the_service_is_up_after_the_boot_start_with_the_feature_on(tmp_path: Path) -> None:
    app, host = _host(tmp_path, on=True)
    try:
        asyncio.run(host.start())
        assert getattr(app.state, routes.APP_ATTR, None) is not None
    finally:
        _stop(app)


def test_nothing_starts_at_boot_with_the_feature_off(tmp_path: Path) -> None:
    app, host = _host(tmp_path, on=False)
    asyncio.run(host.start())
    assert getattr(app.state, routes.APP_ATTR, None) is None
    assert list(tmp_path.rglob("sessionchat.db*")) == []


def test_switching_the_feature_on_starts_the_service_without_a_restart(tmp_path: Path) -> None:
    app, host = _host(tmp_path, on=False)
    try:
        asyncio.run(host.start())
        assert getattr(app.state, routes.APP_ATTR, None) is None
        owner_state.update(tmp_path, CPLUG.manifest, None, lambda s: replace(s, enabled=True))
        asyncio.run(host.switched("sessionchat", True))
        assert getattr(app.state, routes.APP_ATTR, None) is not None
    finally:
        _stop(app)
