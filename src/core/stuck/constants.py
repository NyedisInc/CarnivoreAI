
from __future__ import annotations

from datetime import timedelta
from typing import FrozenSet, Tuple

SHELL_MIN_AGE: timedelta = timedelta(minutes=60)
SHELL_QUIET: timedelta = timedelta(minutes=15)
SLEEP_LOOP_MIN_AGE: timedelta = timedelta(minutes=60)
PARKED_WAIT: timedelta = timedelta(minutes=60)
FROZEN_PANE: timedelta = timedelta(minutes=10)
OPEN_TOOL_CALL: timedelta = timedelta(minutes=30)
CODEX_SILENT: timedelta = timedelta(minutes=15)

LEFTOVER_MIN_AGE: timedelta = timedelta(minutes=10)

CARRY_OVER_SECONDS: float = 300.0
ANNOUNCED_GRACE_MARGIN_SECONDS: float = 120.0
ANNOUNCED_STARTUP_GRACE_SECONDS: float = max(FROZEN_PANE, CODEX_SILENT).total_seconds() + ANNOUNCED_GRACE_MARGIN_SECONDS

PROCESS_READ_INTERVAL_SECONDS: float = 60.0

KIND_LEFTOVER_SHELL = "leftover_shell"
KIND_SLEEP_LOOP = "sleep_loop"
KIND_LONG_SHELL = "long_shell"
KIND_PARKED_WAIT = "parked_wait"
KIND_STALLED_AGENT = "stalled_agent"
KIND_FROZEN_PANE = "frozen_pane"
KIND_OPEN_TOOL_CALL = "open_tool_call"
KIND_CODEX_SILENT = "codex_silent"

SHELL_KIND_ORDER: Tuple[str, ...] = (KIND_LEFTOVER_SHELL, KIND_SLEEP_LOOP, KIND_LONG_SHELL)
ALL_KINDS: Tuple[str, ...] = SHELL_KIND_ORDER + (
    KIND_PARKED_WAIT, KIND_STALLED_AGENT, KIND_FROZEN_PANE, KIND_OPEN_TOOL_CALL, KIND_CODEX_SILENT,
)

AGENT_TOOL_NAMES = frozenset({"Agent", "Task", "Workflow"})

OWNER_PARKED = "parked"
OWNER_DONE = "done"
OWNER_RUNNING = "running"
OWNER_UNKNOWN = "unknown"

MAX_ITEMS: int = 20
MAX_ITEMS_SEEN: int = 200
MAX_DETAIL_CHARS: int = 160
MAX_ALLOW_PATTERNS: int = 50
MAX_ALLOW_PATTERN_CHARS: int = 120
ALLOW_CONFIG_KEY: str = "stuck_allow_patterns"

COMMAND_KINDS = frozenset(SHELL_KIND_ORDER)

EXPECTED_DB_NAME: str = "stuck_expected.db"
EXPECTED_MAX_ENTRIES: int = 500
EXPECTED_MAX_PER_SESSION: int = 50
EXPECTED_RETENTION_DAYS: int = 30
EXPECTED_TOUCH_INTERVAL: timedelta = timedelta(days=1)
EXPECTED_RETRY_SECONDS: float = 30.0
EXPECTED_BUSY_SECONDS: float = 0.5
EXPECTED_BUSY_RETRY_SECONDS: float = 2.0
EXPECTED_HOLD_SECONDS: float = 90.0
EXPECTED_DAMAGED_SUFFIX: str = ".damaged-"
EXPECTED_KEY_CHARS: int = 24

TIMER_GRACE: timedelta = timedelta(minutes=5)
TIMER_START_SLACK: timedelta = timedelta(minutes=2)
TIMER_MAX_COVER: timedelta = timedelta(hours=24)
OWN_LOG_SKIP_ROOTS: Tuple[str, ...] = ("/Volumes", "/Network", "/net", "/mnt", "/media", "/run/media")

OWN_LOG_CLOCK_SLACK: timedelta = timedelta(minutes=2)

SHELL_PROGRAM_NAMES: FrozenSet[str] = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "fish", "tcsh", "csh"})
OWN_LOG_MAX_DESCRIPTORS: int = 32
OWN_LOG_MAX_PEERS: int = 64
OWN_LOG_PEER_MAX_DESCRIPTORS: int = 1024
OWN_LOG_SHARED_ROOTS: Tuple[str, ...] = ("/var/log", "/private/var/log", "/var/db", "/private/var/db", "/var/lib", "/var/run", "/private/var/run",
                                         "/run", "/var/spool", "/private/var/spool", "/proc", "/sys")
OWN_LOG_CLOUD_MARKERS: Tuple[str, ...] = ("/Library/Mobile Documents", "/Library/CloudStorage")
OWN_LOG_SHARED_MARKER: str = "/Library/Logs/"
OWN_LOG_EXCLUDED_SUFFIXES: Tuple[str, ...] = (".db", ".db3", ".sqlite", ".sqlite3", "-wal", "-shm", "-journal", ".lock", ".lck", ".pid", ".pidfile")
OWN_LOG_EXCLUDED_NAMES: FrozenSet[str] = frozenset({"lock", "lockfile", "pid", "pidfile"})
