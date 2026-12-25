
from __future__ import annotations

from typing import Tuple

BROWSERS = "browsers"
LAYOUTS = "layouts"
TOASTS = "toasts"
PROJECTS = "projects"
COMPANIES = "companies"
APPROVALS = "approvals"
PROVIDER_LEDGER = "provider_ledger"
ACCOUNT_SWITCH = "account_switch"
AUTO_SLEEP = "auto_sleep"
BEAST_MODE = "beast_mode"
SWARM_SWITCH = "swarm_switch"
RESTORE_OFFER = "restore_offer"
ITEM_SETTINGS = "item_settings"
CLIENT_BUILD = "client_build"

CATALOG = "catalog"

MACHINE_STATS = "machine_stats"

PACK_CPU = "pack_cpu"

PANE_FACTS = "pane_facts"

SESSION_USAGE = "session_usage"

GIT_STATUS = "git_status"

AI_CALLS = "ai_calls"
CUSTOM_DOMAIN = "custom_domain"
CROSSTALK = "crosstalk"
NOTIFICATION_SETTINGS = "notification_settings"
SWARM_ROSTER = "swarm_roster"
SWARM_AGENT = "swarm_agent"
BOOKMARKS = "bookmarks"
CHECKPOINTS = "checkpoints"


SWARM_NODE_ORDER = "swarm_node_order"

AUTOMATIONS = "automations"
AUTOMATION_RUNS = "automation_runs"
AUTOMATION_LOG = "automation_log"
AUTOMATION_COMMANDS = "automation_commands"
MODS = "mods"
LOCAL_SKILLS = "local_skills"

PACK_MACHINES = "pack_machines"

COMPUTERS = "computers"

PACK_KNOCKS = "pack_knocks"

PACK_ROSTER = "pack_roster"

PACK_RELAY = "pack_relay"
PACK_RELAY_OFFER = "pack_relay_offer"
PACK_SKILLS = "pack_skills"
PACK_OPS = "pack_ops"
PACK_JOBS = "pack_jobs"

STATS_FEED = "stats_feed"

THEMES = "themes"

MESSAGING = "messaging"
SESSION_TASKS = "session_tasks"
SESSION_TIMELINE = "session_timeline"
TIMELINE = "timeline"
BROWSER_SELECT = "browser_select"
UI_SHOW = "ui_show"
BROWSER_PAGES = "browser_pages"
OPEN_FILES = "open_files"
ROW_LOOKS = "row_looks"
CPLUG_UI = "cplug_ui"
CPLUG_TOPIC = "cplug_topic"
CPLUG_INSPECTOR = "cplug_inspector"
CPLUG_SLOTS = "cplug_slots"
ALL_KEY = "*"
KEY_SEPARATOR = ":"

PIPELINE = "pipeline"

SERVER_LOG = "server_log"

EXPORTS = "exports"

APP_UPDATE = "app_update"

DESKTOP_PREFERENCES = "desktop_preferences"

CATALOG_SUBMISSIONS = "catalog_submissions"

ARGENT_HOLDS = "argent_holds"
ARGENT_STATUS = "argent_status"
ARGENT_WORK_ITEMS = "argent_work_items"
ARGENT_ROLLOUT = "argent_rollout"
ARGENT_COST = "argent_cost"
ARGENT_WRITEBACK = "argent_writeback"
ARGENT_BUDGET_REQUESTS = "argent_budget_requests"
ARGENT_PAIR = "argent_pair"
PACK_GLOBAL_SYNC = "pack_global_sync"
PACK_TRACKS_MASTER = "pack_tracks_master"
PHONE_LINK = "phone_link"

RUNS = "runs"

RESOURCE_TOPICS: Tuple[str, ...] = (
    BROWSERS, LAYOUTS, TOASTS, PROJECTS, APPROVALS, PROVIDER_LEDGER,
    ACCOUNT_SWITCH, AUTO_SLEEP, BEAST_MODE, SWARM_SWITCH, RESTORE_OFFER, ITEM_SETTINGS, CLIENT_BUILD, CATALOG, PANE_FACTS,
    MACHINE_STATS, PACK_CPU, CUSTOM_DOMAIN, CROSSTALK, NOTIFICATION_SETTINGS, COMPANIES,
    SWARM_ROSTER, SWARM_AGENT, GIT_STATUS, SWARM_NODE_ORDER, AUTOMATIONS, AUTOMATION_RUNS, BOOKMARKS, CHECKPOINTS, AUTOMATION_LOG, AUTOMATION_COMMANDS, MODS,
    LOCAL_SKILLS, THEMES, MESSAGING, SESSION_TASKS, SESSION_TIMELINE, TIMELINE, PACK_MACHINES, COMPUTERS, PACK_KNOCKS, PACK_ROSTER, PACK_RELAY, PACK_RELAY_OFFER, PACK_OPS, PACK_JOBS, PACK_SKILLS,
    STATS_FEED, BROWSER_SELECT, UI_SHOW, BROWSER_PAGES, AI_CALLS, PIPELINE, OPEN_FILES, ROW_LOOKS, SERVER_LOG, EXPORTS,
    CPLUG_UI, CPLUG_TOPIC, CPLUG_INSPECTOR, CPLUG_SLOTS, APP_UPDATE, DESKTOP_PREFERENCES, CATALOG_SUBMISSIONS, SESSION_USAGE, ARGENT_HOLDS, ARGENT_STATUS, ARGENT_WORK_ITEMS, ARGENT_ROLLOUT, ARGENT_COST, ARGENT_PAIR, ARGENT_WRITEBACK, ARGENT_BUDGET_REQUESTS, PACK_GLOBAL_SYNC, PACK_TRACKS_MASTER, PHONE_LINK,
    RUNS,
)


_all_topics: Tuple[str, ...] = ()


def all_topics() -> Tuple[str, ...]:
    global _all_topics
    if not _all_topics:
        from src.plugins.host.runtime import topic_families  # noqa: PLC0415

        _all_topics = RESOURCE_TOPICS + topic_families()
    return _all_topics


def keyed(family: str, key: str) -> str:
    return f"{family}{KEY_SEPARATOR}{key}"


PROJECTS_WORK = keyed(PROJECTS, "work")


def family_of(topic: str) -> str:
    return topic.split(KEY_SEPARATOR, 1)[0]
