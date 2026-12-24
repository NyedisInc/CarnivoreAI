
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src.core.app_alerts import constants as K

NEEDS_YOU, FYI, QUESTION = "needs_you", "fyi", "question"
KINDS: Tuple[str, ...] = (NEEDS_YOU, FYI, QUESTION)

SOURCE_NAME_PARAMS: Tuple[str, ...] = ("agent", "session", "plugin", "automation", "provider")

RECHECK_PREFIXES: Tuple[str, ...] = ("backup_health.", "self_check.")

SYSTEM_PANES: Dict[str, str] = {
    "full_disk_access": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
    "privacy_security": "x-apple.systempreferences:com.apple.preference.security",
}

_P = K.KEY_PREFIX

CLEAR_FREEZE_ID = "clear_freeze"


def _a(name: str) -> str:
    return f"{_P}action.{name}"


def _link(action_id: str, href: str) -> Dict[str, Any]:
    return {"id": action_id, "label_key": _a(action_id), "href": href}


def _recheck() -> Dict[str, Any]:
    return {"id": "recheck", "label_key": _a("recheck"), "method": "POST", "route": "/alerts/{id}/recheck"}


def clear_freeze_action() -> Dict[str, Any]:
    return {"id": CLEAR_FREEZE_ID, "label_key": _a("clear_freeze"), "done_key": _a("clear_freeze.done"), "method": "POST",
            "route": "/cplugs/save/mass-gone/clear"}


def _update_codex() -> Dict[str, Any]:
    return {"id": "update_codex", "label_key": _a("update_codex"), "done_key": _a("update_codex.done"),
            "done_keys": {"current": _a("update_codex.current")}, "method": "POST",
            "route": "/agents/codex/update",
            "refusals": {"codex_update_failed": f"{_P}codex_update.failed", "codex_update_running": f"{_P}codex_update.running"}}


def _privacy() -> Dict[str, Any]:
    return {"id": "open_privacy", "label_key": _a("open_privacy"), "method": "POST",
            "route": "/alerts/open-system-settings", "body": {"pane": "full_disk_access"}}


def _security() -> Dict[str, Any]:
    return {"id": "open_security", "label_key": _a("open_security"), "method": "POST",
            "route": "/alerts/open-system-settings", "body": {"pane": "privacy_security"}}


_BACKUPS = "#plugins/save/settings"


@dataclass(frozen=True)
class Source:

    label_key: str
    icon: str


@dataclass(frozen=True)
class Declared:

    kind: str
    actions: Tuple[Mapping[str, Any], ...] = ()
    default_detail_key: Optional[str] = None


def _src(name: str, icon: str) -> Source:
    return Source(f"{_P}source.{name}", icon)


SOURCES: Dict[str, Source] = {
    "backup_health": _src("backup_health", "database"),
    "account_notice": _src("account", "star"),
    "sign_in": _src("sign_in", "globe"),
    "phone_link": _src("phone_link", "cloud"),
    "notifications": _src("notifications", "bell"),
    "self_check": _src("self_check", "wrench"),
    "widgets": _src("widgets", "grid"),
    "automations": _src("automations", "bolt"),
    "messaging": _src("messaging", "chat"),
    "pack_skills": _src("pack_skills", "users"),
    "argent": _src("argent", "link"),
    "plugin_registry": _src("plugin_registry", "wrench"),
    "sessions": _src("sessions", "terminal"),
    "provider_ledger": _src("provider_ledger", "link"),
}
FALLBACK_SOURCE = Source(f"{_P}source.other", "bell")


def source_catalog() -> List[Dict[str, str]]:
    seen: Dict[str, Dict[str, str]] = {}
    for src in (*SOURCES.values(), FALLBACK_SOURCE):
        seen.setdefault(src.label_key, {"id": src.label_key.rsplit(".", 1)[-1], "label_key": src.label_key, "icon": src.icon})
    return list(seen.values())

BY_TITLE: Dict[str, Declared] = {
    f"{_P}backup_health.usb_stale.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.usb_missing.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.vault_unavailable.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.vault_stale.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.vault_uncovered.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.vault_over_cap.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.vault_damaged.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.vault_mass_gone.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.vault_frozen.title": Declared(NEEDS_YOU, (clear_freeze_action(), _recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.transcripts_gone_unprotected.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.conversation_not_saved.title": Declared(NEEDS_YOU, (_recheck(), _privacy(), _link("open_backups", _BACKUPS))),
    f"{_P}backup_health.conversation_not_saved.probe.title": Declared(NEEDS_YOU, (_recheck(), _privacy(), _link("open_backups", _BACKUPS))),
    **{f"{_P}backup_health.{name}.title": Declared(NEEDS_YOU, (_recheck(), _link("open_backups", _BACKUPS)))
       for name in ("vault_purge_unverified", "vault_scrub_damaged", "vault_restore_failed", "vault_ledger_unreadable", "vault_held_newer")},
    f"{_P}notifications.destination_disabled.title": Declared(NEEDS_YOU, (_link("open_notification_settings", "#settings/notifications"),)),
    f"{_P}notifications.migration_skipped.title": Declared(NEEDS_YOU, (_link("open_notification_settings", "#settings/notifications"),)),
    f"{_P}account.signed_out.title": Declared(NEEDS_YOU, (_link("sign_in", "#account"),)),
    f"{_P}sign_in.guessing.title": Declared(FYI, (), f"{_P}sign_in.guessing.detail"),
    **{f"{_P}login_expiring.{stage}.title": Declared(NEEDS_YOU, (), f"{_P}login_expiring.{stage}.detail") for stage in ("soon", "urgent")},
    f"{_P}login_expiring.tomorrow.title": Declared(NEEDS_YOU, (), f"{_P}login_expiring.soon.detail"),
    f"{_P}phone_link.repair.title": Declared(NEEDS_YOU, (_link("pair_device", "#settings/remote"),)),
    f"{_P}self_check.full_disk_access.title": Declared(NEEDS_YOU, (_privacy(),)),
    f"{_P}self_check.codex_helpers.blocked.title": Declared(NEEDS_YOU, (_security(), _recheck())),
    f"{_P}self_check.codex_npm_restore.title": Declared(NEEDS_YOU, (_recheck(),)),
    f"{_P}self_check.codex_npm_waiting.title": Declared(FYI, (_recheck(),)),
    f"{_P}self_check.codex_npm_stuck.title": Declared(NEEDS_YOU, (_recheck(),)),
    f"{_P}self_check.codex_approval.title": Declared(NEEDS_YOU, (_recheck(),)),
    f"{_P}self_check.codex_helpers.host_failed.title": Declared(NEEDS_YOU, (_recheck(),)),
    f"{_P}screens.new.title": Declared(FYI, (), f"{_P}screens.new.detail"),
    f"{_P}self_check.codex_helpers.repaired.title": Declared(FYI, (), f"{_P}self_check.codex_helpers.repaired.detail"),
    f"{_P}self_check.codex_update.title": Declared(FYI, (_update_codex(),)),
    f"{_P}codex_install.ready.title": Declared(FYI, (_link("open_launch_profiles", "#launch-profiles"),), f"{_P}codex_install.ready.detail"),
    f"{_P}messaging.gap.title": Declared(FYI, (), f"{_P}detail.messaging_gap"),
    f"{_P}widget.report.title": Declared(FYI, (_link("open_widgets", "#widgets"),)),
    f"{_P}automation.report.title": Declared(FYI),
    f"{_P}automation.failed.title": Declared(NEEDS_YOU),
    f"{_P}automation.alerted.title": Declared(NEEDS_YOU),
    f"{_P}automation.not_run.title": Declared(NEEDS_YOU),
    f"{_P}automation.not_run.unnamed.title": Declared(NEEDS_YOU),
    f"{_P}automation.not_run.repeated.title": Declared(NEEDS_YOU),
    f"{_P}automation.not_run.repeated.unnamed.title": Declared(NEEDS_YOU),
    f"{_P}automation.notice.title": Declared(FYI),
    f"{_P}cplug_moved.title": Declared(NEEDS_YOU, (_link("open_warez", "#warez"),)),
    f"{_P}pack_skills.alpha_changed.title": Declared(NEEDS_YOU),
    f"{_P}pack_skills.placer_gone.title": Declared(NEEDS_YOU),
    f"{_P}pack_skills.edit_replaced.title": Declared(FYI),
    f"{_P}pack_skills.edits_replaced.title": Declared(FYI),
    f"{_P}pack_skills.settings_refused.title": Declared(NEEDS_YOU),
    f"{_P}plugin_registry.migration_refused.title": Declared(FYI, default_detail_key=f"{_P}plugin_registry.migration_refused.detail"),
    f"{_P}plugin_registry.older_copy.title": Declared(NEEDS_YOU, default_detail_key=f"{_P}plugin_registry.older_copy.detail"),
    f"{_P}plugin_registry.restored_backup.title": Declared(FYI, default_detail_key=f"{_P}plugin_registry.restored_backup.detail"),
    f"{_P}plugin_registry.read_only.title": Declared(NEEDS_YOU, default_detail_key=f"{_P}plugin_registry.read_only.detail"),
    f"{_P}plugin_registry.files_no_space.title": Declared(NEEDS_YOU, default_detail_key=f"{_P}plugin_registry.files_no_space.detail"),
    f"{_P}cplug_rename.held.title": Declared(NEEDS_YOU, default_detail_key=f"{_P}cplug_rename.held.detail"),
    f"{_P}cplug_rename.stuck.title": Declared(NEEDS_YOU, (_link("open_plugins", "#plugins"),)),
    f"{_P}argent.untethered_launch.title": Declared(FYI, (), f"{_P}argent.untethered_launch.detail"),
    f"{_P}argent.queue_overflow.title": Declared(FYI, (), f"{_P}argent.queue_overflow.detail"),
    f"{_P}argent.budget_warn.title": Declared(FYI, (), f"{_P}argent.budget_warn.detail"),
    f"{_P}argent.budget_hold.title": Declared(NEEDS_YOU, (), f"{_P}argent.budget_hold.detail"),
    f"{_P}argent.hold_lifted.title": Declared(FYI, (), f"{_P}argent.hold_lifted.detail"),
    f"{_P}argent.classifier_fix.title": Declared(FYI, (), f"{_P}argent.classifier_fix.detail"),
    f"{_P}argent.pair_login.title": Declared(NEEDS_YOU, (), f"{_P}argent.pair_login.detail"),
    f"{_P}argent.key_expiring.title": Declared(FYI, (), f"{_P}argent.key_expiring.detail"),
    f"{_P}argent.outage.title": Declared(NEEDS_YOU, (), f"{_P}argent.outage.detail"),
    f"{_P}argent.writeback_review.title": Declared(FYI, (), f"{_P}argent.writeback_review.detail"),
    f"{_P}argent.writeback_refused.title": Declared(FYI, (), f"{_P}argent.writeback_refused.detail"),
    f"{_P}argent.writeback_tracker_newer.title": Declared(FYI, (), f"{_P}argent.writeback_tracker_newer.detail"),
    f"{_P}argent.writeback_blocked_secret.title": Declared(FYI, (), f"{_P}argent.writeback_blocked_secret.detail"),
    f"{_P}argent.tracker_wins.title": Declared(FYI, (), f"{_P}argent.tracker_wins.detail"),
    f"{_P}argent.budget_approved.title": Declared(FYI, (), f"{_P}argent.budget_approved.detail"),
    f"{_P}argent.budget_denied.title": Declared(FYI, (), f"{_P}argent.budget_denied.detail"),
    f"{_P}argent.budget_expired.title": Declared(FYI, (), f"{_P}argent.budget_expired.detail"),
    f"{_P}sessions.mass_death.title": Declared(NEEDS_YOU),
    f"{_P}sessions.lead_raw_input.title": Declared(NEEDS_YOU, (), f"{_P}sessions.lead_raw_input.detail"),
    f"{_P}sessions.lead_lockdown_burst.title": Declared(NEEDS_YOU, (), f"{_P}sessions.lead_lockdown_burst.detail"),
    f"{_P}sessions.lead_lockdown_audit_failed.title": Declared(NEEDS_YOU, (), f"{_P}sessions.lead_lockdown_audit_failed.detail"),
    f"{_P}sessions.unsent_in_box.title": Declared(NEEDS_YOU, (), f"{_P}sessions.unsent_in_box.detail"),
    f"{_P}sessions.unsent_uncertain.title": Declared(NEEDS_YOU, (), f"{_P}sessions.unsent_uncertain.detail"),
    f"{_P}session_chat.waiting.title": Declared(NEEDS_YOU, (), f"{_P}session_chat.waiting.detail"),
    **{f"{_P}cplug_runtime.{name}.title": Declared(NEEDS_YOU, (_link("open_plugins", "#plugins"),))
       for name in ("crash_loop", "revoked", "integrity", "files_replaced", "index_expired", "safe_mode", "plugin_alert", "sandbox")},
    f"{_P}cplug_runtime.removed.title": Declared(FYI, (), f"{_P}cplug_runtime.removed.detail_catalog"),
}

BY_KEY_PREFIX: Tuple[Tuple[str, Declared], ...] = (
    ("self_check.", Declared(NEEDS_YOU, (_link("open_settings", "#settings/advanced"),))),
    ("cplug.", Declared(NEEDS_YOU, (_link("open_plugins", "#plugins"),))),
)


def declared_for(key: str, title_key: str) -> Optional[Declared]:
    found = BY_TITLE.get(title_key)
    if found is not None:
        return found
    return next((d for prefix, d in BY_KEY_PREFIX if key.startswith(prefix)), None)


def _fill(action: Mapping[str, Any], alert_id: int) -> Dict[str, Any]:
    out = dict(action)
    if "route" in out:
        out["route"] = str(out["route"]).replace("{id}", str(alert_id))
    if "actions" in out:
        out["actions"] = [_fill(a, alert_id) for a in out["actions"]]
    return out


def _kind_by_severity(severity: str) -> str:
    return FYI if severity == K.SEV_INFO else NEEDS_YOU


def describe(alert_id: int, key: str, source: str, severity: str, title_key: str,
             params: Mapping[str, Any], stored_actions: Sequence[Mapping[str, Any]],
             stored_detail_key: Optional[str]) -> Dict[str, Any]:
    src = SOURCES.get(source, FALLBACK_SOURCE)
    declared = declared_for(key, title_key)
    actions: List[Dict[str, Any]] = [dict(a) for a in stored_actions]
    have = {a.get("id") for a in actions}
    if declared is not None:
        actions += [_fill(a, alert_id) for a in declared.actions if a.get("id") not in have]
    name = next((str(params[p]) for p in SOURCE_NAME_PARAMS if params.get(p)), None)
    kind = declared.kind if declared is not None else _kind_by_severity(severity)
    detail = stored_detail_key
    if detail is None and declared is not None and not actions:
        detail = declared.default_detail_key
    return {"source_label_key": src.label_key, "source_icon": src.icon, "source_name": name, "kind": kind,
            "actions": actions, "detail_key": detail}
