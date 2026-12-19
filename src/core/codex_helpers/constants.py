
from __future__ import annotations

from typing import Tuple

HELPER_NAMES: Tuple[str, ...] = ("codex", "codex-code-mode-host", "codex-exec-server")
HOST_NAME: str = "codex-code-mode-host"

QUARANTINE_ATTR: str = "com.apple.quarantine"
XATTR_PATH: str = "/usr/bin/xattr"
FLAG_USER_APPROVED: int = 0x0040
XATTR_TIMEOUT_SECONDS: float = 2.0

HANDSHAKE_TIMEOUT_SECONDS: float = 5.0
REAP_TIMEOUT_SECONDS: float = 2.0
HOST_ARGS: Tuple[str, ...] = ("--listen", "grpc+stdio://")
H2_CLIENT_PREFACE: bytes = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"
H2_FRAME_HEADER_BYTES: int = 9
H2_TYPE_SETTINGS: int = 0x4
H2_TYPE_GOAWAY: int = 0x7
H2_FLAG_ACK: int = 0x1
MAX_REPLY_BYTES: int = 64 * 1024

HS_READY: str = "ready"
HS_TIMEOUT: str = "timeout"
HS_EXITED: str = "exited"
HS_BAD_REPLY: str = "bad_reply"
HS_SPAWN_FAILED: str = "spawn_failed"

OK: str = "ok"
BLOCKED: str = "blocked"
HOST_FAILED: str = "host_failed"
NOT_APPLICABLE: str = "not_applicable"
VERDICTS: Tuple[str, ...] = (OK, BLOCKED, HOST_FAILED, NOT_APPLICABLE)
FAILING: Tuple[str, ...] = (BLOCKED, HOST_FAILED)

ALERT_SOURCE: str = "self_check"
ALERT_KEY_PREFIX: str = "self_check.codex_helpers."
TITLE_KEYS = {BLOCKED: "app_alert.self_check.codex_helpers.blocked.title", HOST_FAILED: "app_alert.self_check.codex_helpers.host_failed.title"}
DETAIL_KEYS = {BLOCKED: "app_alert.self_check.codex_helpers.blocked.detail", HOST_FAILED: "app_alert.self_check.codex_helpers.host_failed.detail"}
REPAIR_FAILED_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.host_failed.repair_failed.detail"
RESTORE_FAILED_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.host_failed.restore_failed.detail"
REPAIRED_KEY_PREFIX: str = "codex_notice.repaired."
REPAIRED_TITLE_KEY: str = "app_alert.self_check.codex_helpers.repaired.title"
REPAIRED_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.repaired.detail"
REPAIRED_NOTIFY_VARIANT: str = "codex_helpers_repaired"
NOTIFY_VARIANTS = {BLOCKED: "codex_helpers_blocked", HOST_FAILED: "codex_helpers_host_failed"}
ROW_KEYS = {BLOCKED: "codex_helpers.row.blocked", HOST_FAILED: "codex_helpers.row.host_failed"}

LAUNCH_WAIT_SECONDS: float = HANDSHAKE_TIMEOUT_SECONDS + 3.0
LAUNCH_POLL_SECONDS: float = 0.2
NOTICE_REASON: str = "codex_helpers"

CASK_ROOT_DIR: str = "Caskroom"
CASK_NAME: str = "codex"
CASK_BIN_DIR: str = "bin"
FRESH_INFIX: str = ".fresh-"
STUCK_INFIX: str = ".stuck-"
FAILED_INFIX: str = ".repair-failed-"
STAMP_FORMAT: str = "%Y%m%d-%H%M%S"
STAMP_FORMAT_UTC: str = "%Y%m%d-%H%M%SZ"
HELPER_PROBE_TIMEOUT_SECONDS: float = 20.0
HELPER_PROBE_ARGS: Tuple[str, ...] = ("--help",)
REPAIR_TOTAL_SECONDS: float = 120.0

REPAIR_REPAIRED: str = "repaired"
REPAIR_FAILED: str = "failed"
REPAIR_NOT_CASK: str = "not_cask"
STEP_COPY: str = "copy"
STEP_COMPARE: str = "compare"
STEP_PROBE: str = "probe"
STEP_SWAP: str = "swap"
STEP_RECHECK: str = "recheck"
STEP_TIMEOUT: str = "timeout"

UPDATE_CHECK_TIMEOUT_SECONDS: float = 120.0
UPGRADE_TIMEOUT_SECONDS: float = 600.0
UPDATE_CACHE_SECONDS: float = 3600.0
BREW_AUTO_UPDATE_SECONDS: int = 3600
BREW_DETAIL_CHARS: int = 600
UPDATE_KEY_PREFIX: str = "codex_notice.update."
UPDATE_TITLE_KEY: str = "app_alert.self_check.codex_update.title"
UPDATE_DETAIL_KEY: str = "app_alert.self_check.codex_update.detail"
UPDATE_NOTIFY_VARIANT: str = "codex_update_available"
UPDATE_ROUTE: str = "/agents/codex/update"
UPDATE_FAILED_CODE: str = "codex_update_failed"
UPDATE_RUNNING_CODE: str = "codex_update_running"

REPAIR_SKIPPED: str = "skipped"
STEP_ORIGINAL_ANSWERS: str = "original_answers"
STEP_UNSETTLED: str = "unsettled"
STEP_CHANGED: str = "changed"
BREW_TERM_GRACE_SECONDS: float = 10.0
REPAIR_STATE_FILE: str = "codex_repair_state.json"
RENAME_SWAP_FLAG: int = 0x2
REPAIR_LOCK_FILE: str = ".carnivore-repair.lock"

REPAIR_MAX_PER_WINDOW: int = 3
REPAIR_WINDOW_SECONDS: float = 24 * 3600.0
REPAIR_MIN_GAP_SECONDS: float = 30 * 60.0
REPAIR_HOLD_WINDOW_SECONDS: float = REPAIR_WINDOW_SECONDS
REPAIR_HISTORY_KEEP: int = 10
STUCK_KEEP: int = 1
DID_NOT_HOLD_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.host_failed.did_not_hold.detail"
DID_NOT_HOLD_UPDATE_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.host_failed.did_not_hold_update.detail"
REPAIRED_AGAIN_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.repaired_again.detail"
REPAIR_GIVE_UP_STREAK: int = 3
GAVE_UP_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.host_failed.gave_up.detail"
GAVE_UP_UPDATE_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.host_failed.gave_up_update.detail"

APPROVAL_KEY_PREFIX: str = "self_check.codex_approval."
APPROVAL_TITLE_KEY: str = "app_alert.self_check.codex_approval.title"
APPROVAL_DETAIL_KEY: str = "app_alert.self_check.codex_approval.detail"
APPROVAL_NOTIFY_VARIANT: str = "codex_helpers_approval"

NPM_SCOPE_DIR: str = "@openai"
NPM_PACKAGE_DIR: str = "codex"
NPM_PACKAGE_NAME: str = "@openai/codex"
NPM_ENTRY_FILE: str = "codex.js"
NPM_NATIVE_GLOB: str = "codex-*/vendor/*/bin"
NPM_ROOT_DIR: str = "node_modules"
KIND_CASK: str = "cask"
KIND_NPM: str = "npm"
KIND_OTHER: str = "other"
NPM_VIEW_TIMEOUT_SECONDS: float = 60.0
NPM_INSTALL_TIMEOUT_SECONDS: float = 600.0
NPM_PROBE_TIMEOUT_SECONDS: float = 30.0
NPM_ENV: Tuple[Tuple[str, str], ...] = (("npm_config_update_notifier", "false"), ("npm_config_fund", "false"),
                                        ("npm_config_audit", "false"), ("npm_config_loglevel", "error"))
STAGING_DIR_PREFIX: str = "carnivore-codex-npm-"

CODESIGN_PATH: str = "/usr/bin/codesign"
OPENAI_TEAM_ID: str = "2DC432GLL2"
CODESIGN_TEAM_REQUIREMENT: str = f'anchor apple generic and certificate leaf[subject.OU] = "{OPENAI_TEAM_ID}"'
CODESIGN_STRICT_ARGS: Tuple[str, ...] = ("--verify", "--strict", f"-R={CODESIGN_TEAM_REQUIREMENT}")
CODESIGN_NOTARIZED_ARGS: Tuple[str, ...] = ("--verify", "-R=notarized", "--check-notarization")
NPM_FAILED_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.host_failed.npm_failed.detail"

EXACT_VERSION_PATTERN: str = r"\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?"
NPM_INSTALL_FLAGS: Tuple[str, ...] = ("--ignore-scripts", "--no-audit", "--no-fund")
NEUTRAL_CWD: str = "/"
BACKUP_PREFIX: str = ".carnivore-codex-backup-"
BACKUP_NAME_TRIES: int = 50
STAGING_SWEEP_SECONDS: float = 24 * 3600.0
MACHO_MAGICS: Tuple[bytes, ...] = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce",
                                    b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")
REQUIRED_PROGRAMS: Tuple[str, ...] = ("codex", HOST_NAME)
NPM_REPAIRED_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.repaired_npm.detail"
NPM_REPAIRED_AGAIN_DETAIL_KEY: str = "app_alert.self_check.codex_helpers.repaired_npm_again.detail"
NPM_RESTORE_KEY_PREFIX: str = "self_check.codex_npm_restore."
NPM_RESTORE_TITLE_KEY: str = "app_alert.self_check.codex_npm_restore.title"
NPM_RESTORE_DETAIL_KEY: str = "app_alert.self_check.codex_npm_restore.detail"
NPM_WAITING_TITLE_KEY: str = "app_alert.self_check.codex_npm_waiting.title"
NPM_WAITING_DETAIL_KEY: str = "app_alert.self_check.codex_npm_waiting.detail"
NPM_STUCK_TITLE_KEY: str = "app_alert.self_check.codex_npm_stuck.title"
NPM_STUCK_DETAIL_KEY: str = "app_alert.self_check.codex_npm_stuck.detail"
CANNOT_RUN_CODE: int = 127
RECOVERY_UNKNOWN_PASSES: int = 3
RECOVERY_UNKNOWN_GAP_SECONDS: float = 8 * 60.0
UNPROVEN_BACKUPS_KEPT: int = 2
RECOVERY_STUCK_SECONDS: float = 3600.0
CHILD_UNKNOWN_SECONDS: float = 15 * 60.0

NPM_SIBLING_GLOB: str = ".codex-*"
NPM_SIBLING_SECONDS: float = 30 * 60.0
NPM_QUIET_SECONDS: float = 5 * 60.0
