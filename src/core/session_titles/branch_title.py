
from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Iterable, Optional

BRANCH_SUFFIX_PATTERN: re.Pattern[str] = re.compile(r" \(Branch(?: (\d+))?\)$")

FALLBACK_BRANCH_STEM: str = "Branched session"

DERIVED_FROM_RECORD_TYPE: str = "derived-from"

BRANCH_VIA: str = "branch"

SWITCH_NAME_WINDOW: timedelta = timedelta(seconds=2)


def branch_stem(title: Optional[str]) -> Optional[str]:
    if not title:
        return None
    match = BRANCH_SUFFIX_PATTERN.search(title.strip())
    if match is None:
        return None
    return title.strip()[: match.start()].strip()


def records_show_branch(records: Iterable[Any]) -> bool:
    for record in records:
        if not isinstance(record, dict) or record.get("type") != DERIVED_FROM_RECORD_TYPE:
            continue
        sources = record.get("sessions")
        if not isinstance(sources, list):
            continue
        if any(isinstance(src, dict) and src.get("via") == BRANCH_VIA for src in sources):
            return True
    return False


def registry_named_at_switch(record: Any, observed: str) -> bool:
    if record is None or not getattr(record, "known", False):
        return False
    if (record.name or "").strip() != observed:
        return False
    since, switched = record.name_since, record.session_since
    if since is None or switched is None:
        return False
    return abs(since - switched) <= SWITCH_NAME_WINDOW


def is_automatic_branch_title(
    observed: Optional[str],
    *,
    prior_names: Iterable[Optional[str]],
    transcript_branched: bool,
    named_at_switch: bool,
) -> bool:
    stem = branch_stem(observed)
    if stem is None:
        return False
    if transcript_branched or named_at_switch:
        return True
    carried = {(name or "").strip() for name in prior_names} - {""}
    return bool(stem) and stem in carried


def automatic_branch_title_for_row(
    observed: Optional[str],
    *,
    visible: Optional[str],
    recorded: Optional[str],
    transcript_branched: bool,
    tmux_name: str,
    claude_session_uuid: str,
) -> bool:
    if branch_stem(observed) is None or observed == (visible or "").strip():
        return False
    prior = (recorded, visible)
    if is_automatic_branch_title(observed, prior_names=prior,
                                 transcript_branched=transcript_branched,
                                 named_at_switch=False):
        return True

    from src.core.attention.registry_index import registry_for_session

    record = registry_for_session(tmux_name=tmux_name, claude_session_uuid=claude_session_uuid)
    return is_automatic_branch_title(observed, prior_names=prior,
                                     transcript_branched=False,
                                     named_at_switch=registry_named_at_switch(record, str(observed)))


__all__ = [
    "BRANCH_SUFFIX_PATTERN",
    "BRANCH_VIA",
    "DERIVED_FROM_RECORD_TYPE",
    "FALLBACK_BRANCH_STEM",
    "SWITCH_NAME_WINDOW",
    "automatic_branch_title_for_row",
    "branch_stem",
    "is_automatic_branch_title",
    "records_show_branch",
    "registry_named_at_switch",
]
