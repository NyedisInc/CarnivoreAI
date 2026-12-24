
from __future__ import annotations

from typing import Any, Callable, Tuple

import pytest

from tests.helpers.one_shot_fakes import CREATED_ID, FakeBackend, _client, clear_screen  # noqa: F401


@pytest.fixture(autouse=True)
def _no_dialog(clear_screen: None) -> None:  # noqa: F811
    pass


@pytest.fixture
def one_shot_client() -> Callable[..., Tuple[Any, FakeBackend]]:
    return _client


@pytest.fixture
def created_id() -> str:
    return CREATED_ID
