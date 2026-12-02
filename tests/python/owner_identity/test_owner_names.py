
from __future__ import annotations

from typing import Iterator

import pytest

from src.core import ui_preferences
from src.core.owner_identity import identity, names


@pytest.fixture()
def state(monkeypatch) -> Iterator[dict]:
    values: dict = {}
    monkeypatch.setattr(identity, "os_account_full_name", lambda uid=None: None)
    names.install(lambda: {"values": dict(values)})
    yield values
    names.uninstall()


def test_aliases_are_trimmed_deduplicated_and_clearable() -> None:
    assert ui_preferences.validate_changes({"owner_aliases": [" ccsliinc ", "CCSLIINC", "jo"]}) == {"owner_aliases": ["ccsliinc", "jo"]}
    assert ui_preferences.validate_changes({"owner_aliases": []}) == {"owner_aliases": []}
    assert ui_preferences.validate_changes({"owner_aliases": None}) == {"owner_aliases": None}


@pytest.mark.parametrize("bad", [[""], ["  "], ["x" * 61], ["tab\there"], [str(i) for i in range(21)], "ccsliinc", [1]])
def test_aliases_refuse_bad_values(bad) -> None:
    with pytest.raises(ValueError):
        ui_preferences.validate_changes({"owner_aliases": bad})


def test_nothing_set_and_no_os_name_is_no_name(state) -> None:
    assert names.owner_names() == names.OwnerNames("", ())


def test_the_stored_name_and_aliases_are_read(state) -> None:
    state.update({"owner_display_name": "Sam", "owner_aliases": ["sam99"]})
    assert names.owner_names() == names.OwnerNames("Sam", ("sam99",))


def test_the_os_full_name_is_the_fallback_and_a_stored_name_wins(state, monkeypatch) -> None:
    monkeypatch.setattr(identity, "os_account_full_name", lambda uid=None: "Pat Kim")
    assert names.owner_names().name == "Pat Kim"
    state["owner_display_name"] = "Sam"
    assert names.owner_names().name == "Sam"


def test_a_failing_reader_keeps_the_last_names_read(state) -> None:
    state["owner_display_name"] = "Sam"
    assert names.owner_names().name == "Sam"

    def broken() -> dict:
        raise OSError("disk")

    names.install(broken)
    assert names.owner_names().name == "Sam"
