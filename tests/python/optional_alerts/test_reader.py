
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict

import pytest

from src.core.ui_preferences import optional_alerts


def _state(values: Any) -> SimpleNamespace:
    return SimpleNamespace(ui_preferences_store=SimpleNamespace(read=lambda: {"values": values}))


@pytest.mark.parametrize("values", [{}, {"optional_alerts": None}, {"optional_alerts": "yes"}, {"optional_alerts": 1}, {"optional_alerts": False}])
def test_anything_but_a_stored_true_is_off(values: Dict[str, Any]) -> None:
    assert optional_alerts.enabled(_state(values)) is False


def test_a_stored_true_is_on() -> None:
    assert optional_alerts.enabled(_state({"optional_alerts": True})) is True


def test_no_state_or_no_store_is_off() -> None:
    assert optional_alerts.enabled(None) is False
    assert optional_alerts.enabled(SimpleNamespace()) is False


def test_an_unreadable_store_is_off_and_does_not_raise() -> None:
    def boom() -> Dict[str, Any]:
        raise OSError("disk")

    assert optional_alerts.enabled(SimpleNamespace(ui_preferences_store=SimpleNamespace(read=boom))) is False
