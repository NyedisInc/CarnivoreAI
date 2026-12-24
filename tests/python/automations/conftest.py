
from __future__ import annotations

import pytest

from src.core.automations import targets


@pytest.fixture(autouse=True)
def _no_leaked_validators(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(targets, "VALIDATORS", {})
