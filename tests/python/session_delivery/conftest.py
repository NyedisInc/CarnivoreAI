
from __future__ import annotations

from typing import Any, Callable, Tuple

import pytest

from tests.helpers.one_shot_fakes import CREATED_ID, FakeBackend, _client


@pytest.fixture
def one_shot_client() -> Callable[..., Tuple[Any, FakeBackend]]:
    return _client


@pytest.fixture
def created_id() -> str:
    return CREATED_ID
