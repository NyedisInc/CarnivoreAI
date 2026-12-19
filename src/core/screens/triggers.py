
from __future__ import annotations

from typing import Any, Tuple

from src.core.approvals.extract import KIND_OTHER, KIND_UNREADABLE
from src.core.attention.registry_record import REG_WAITING
from src.core.attention.startup_undecoded import DECODABLE_KINDS
from src.core.session_startup_gate import SCREEN_UNRECOGNIZED

TRIGGER_WAITING_NO_DIALOG = "waiting_no_dialog"
TRIGGER_STARTUP_UNRECOGNIZED = "startup_unrecognized"
TRIGGER_STARTUP_UNDECODED = "startup_undecoded"
TRIGGER_DIALOG_OTHER = "dialog_other"
TRIGGER_DIALOG_UNREADABLE = "dialog_unreadable"
TRIGGER_CODEX_NO_MARKER = "codex_no_marker"
TRIGGER_MANIFEST_NO_MATCH = "manifest_no_match"
TRIGGERS: Tuple[str, ...] = (
    TRIGGER_WAITING_NO_DIALOG, TRIGGER_STARTUP_UNRECOGNIZED, TRIGGER_STARTUP_UNDECODED, TRIGGER_DIALOG_OTHER,
    TRIGGER_DIALOG_UNREADABLE, TRIGGER_CODEX_NO_MARKER, TRIGGER_MANIFEST_NO_MATCH,
)


def triggers_for(evidence: Any) -> Tuple[str, ...]:
    found = []
    registry, pane, dialog = evidence.registry, evidence.pane, evidence.dialog
    if (registry.known and registry.status == REG_WAITING and pane is not None and pane.shows_no_dialog
            and dialog is None):
        found.append(TRIGGER_WAITING_NO_DIALOG)
    screen = evidence.startup_screen
    if screen is not None and screen.kind == SCREEN_UNRECOGNIZED:
        found.append(TRIGGER_STARTUP_UNRECOGNIZED)
    if screen is not None and screen.matched and screen.kind in DECODABLE_KINDS and dialog is None:
        found.append(TRIGGER_STARTUP_UNDECODED)
    if dialog is not None and dialog.kind == KIND_OTHER and dialog.startup_kind is None:
        found.append(TRIGGER_DIALOG_OTHER)
    if dialog is not None and dialog.kind == KIND_UNREADABLE:
        found.append(TRIGGER_DIALOG_UNREADABLE)
    facts = getattr(evidence.codex, "pane", None) if evidence.codex is not None else None
    if facts is not None and None not in (facts.approval_dialog, facts.trust_dialog, facts.resting_prompt, facts.working_marker):
        if not (facts.approval_dialog or facts.trust_dialog or facts.resting_prompt or facts.working_marker):
            found.append(TRIGGER_CODEX_NO_MARKER)
    manifest = evidence.manifest
    if manifest is not None and manifest.state is None and manifest.rule is None and manifest.code is None:
        found.append(TRIGGER_MANIFEST_NO_MATCH)
    return tuple(found)
