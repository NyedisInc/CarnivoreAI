
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.core.claude_title_sync import (
    CUSTOM_TITLE_FOUND,
    TITLE_APPLIED,
    TITLE_BRANCH_KEPT,
    TITLE_UNCHANGED,
    CustomTitleRead,
    decide_title_application,
)
from src.core.session_titles.branch_title import (
    branch_stem,
    is_automatic_branch_title,
    records_show_branch,
    registry_named_at_switch,
)

SWITCH = datetime(2026, 12, 9, 12, 48, 50, tzinfo=timezone.utc)


@pytest.mark.parametrize(("title", "stem"), [
    ("Notes (Branch)", "Notes"),
    ("Notes (Branch 2)", "Notes"),
    ("Branched session (Branch)", "Branched session"),
    ("Notes", None),
    ("Notes (Branch) extra", None),
    ("Notes (branch)", None),
    (None, None),
])
def test_branch_stem_reads_only_claude_codes_suffix(title, stem):
    assert branch_stem(title) == stem


def test_records_show_branch_needs_a_branch_source():
    resume = {"type": "derived-from", "sessions": [{"via": "resume"}, {"via": "compact"}]}
    branch = {"type": "derived-from", "sessions": [{"via": "resume"}, {"via": "branch"}]}
    assert records_show_branch([resume]) is False
    assert records_show_branch([resume, branch]) is True
    assert records_show_branch([{"type": "derived-from", "sessions": "branch"}]) is False


def _record(name, *, name_gap_ms, known=True):
    return SimpleNamespace(known=known, name=name, session_since=SWITCH,
                           name_since=SWITCH + timedelta(milliseconds=name_gap_ms))


def test_registry_named_at_switch_is_a_clock_not_a_source():
    assert registry_named_at_switch(_record("X (Branch)", name_gap_ms=3), "X (Branch)") is True
    assert registry_named_at_switch(_record("X (Branch)", name_gap_ms=95_000), "X (Branch)") is False
    assert registry_named_at_switch(_record("Other", name_gap_ms=3), "X (Branch)") is False
    assert registry_named_at_switch(_record("X (Branch)", name_gap_ms=3, known=False), "X (Branch)") is False
    assert registry_named_at_switch(None, "X (Branch)") is False


def test_the_suffix_alone_never_counts():
    assert is_automatic_branch_title("Branched session (Branch)", prior_names=["Name"],
                                     transcript_branched=False, named_at_switch=False) is False
    assert is_automatic_branch_title("Name (Branch 3)", prior_names=["Name"],
                                     transcript_branched=False, named_at_switch=False) is True
    assert is_automatic_branch_title("Branched session (Branch)", prior_names=[],
                                     transcript_branched=True, named_at_switch=False) is True
    assert is_automatic_branch_title("Plain Rename", prior_names=["Plain Rename"],
                                     transcript_branched=True, named_at_switch=True) is False


def _found(title):
    return CustomTitleRead(CUSTOM_TITLE_FOUND, title=title)


def test_a_branch_title_outranks_the_user_set_registry_heal():
    verdict = decide_title_application(
        _found("Branched session (Branch)"), current_title="Name",
        recorded_claude_title="Name", registry_user_title="Branched session (Branch)",
        automatic_branch_title=True)
    assert verdict.action == TITLE_BRANCH_KEPT
    assert verdict.writes_visible_title is False
    assert verdict.title == "Branched session (Branch)"


def test_a_recorded_branch_title_is_steady():
    verdict = decide_title_application(
        _found("Name (Branch)"), current_title="Name",
        recorded_claude_title="Name (Branch)", registry_user_title="Name (Branch)",
        automatic_branch_title=True)
    assert verdict.action == TITLE_UNCHANGED


def test_an_empty_title_still_takes_the_branch_title():
    verdict = decide_title_application(
        _found("Name (Branch)"), current_title="", recorded_claude_title="Name",
        automatic_branch_title=True)
    assert verdict.action == TITLE_APPLIED
    assert verdict.writes_visible_title is True
