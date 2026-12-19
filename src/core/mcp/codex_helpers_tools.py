
from __future__ import annotations

from src.core.launch_profiles import codex_setup
from src.core.mcp import route_adapters as ra

SPECS = (
    ra.RouteTool(
        name="codex_helpers_status", route="src.api.codex_helpers_routes:get_codex_helpers", gate=ra.READ,
        description="Can the installed Codex start its helper programs? The last check: verdict (ok, blocked: macOS "
                    "quarantined helpers nobody approved; host_failed; not_applicable), version, unapproved helper "
                    "names, each helper's quarantine flag, the code-mode host handshake and a readable text when "
                    "failing. check is null until one ran.",
        invoke=lambda call: call.route(),
    ),
    ra.RouteTool(
        name="codex_helpers_check", route="src.api.codex_helpers_routes:check_codex_helpers", gate=ra.ARRANGE,
        description="Run the Codex helper check now (a few seconds; read only: reads quarantine flags and sends the "
                    "code-mode host one handshake). Raises or clears the version's alert. Answers like codex_helpers_status.",
        invoke=lambda call: call.route(),
    ),
    ra.RouteTool(
        name="codex_update_status", route="src.api.codex_helpers_routes:get_codex_update", gate=ra.READ,
        description="Is a newer Codex out? Works for a Homebrew cask and for an npm global install. Answers applicable "
                    "(false for any other install, or an npm prefix this account cannot write, with the reason in error), "
                    "update_available (null when brew or npm could not say), installed and latest version. Asked at most once an hour.",
        invoke=lambda call: call.route(),
    ),
    ra.RouteTool(
        name="codex_update", route="src.api.codex_helpers_routes:post_codex_update", gate=ra.ACT,
        description="Update Codex: a brew cask upgrade, or for an npm install a staged copy that must pass every check before "
                    "it goes live (no sudo, one at a time, ten minutes at most), then check and repair its helpers. Answers "
                    "outcome (updated, current: nothing to install, failed, not_applicable), both versions, if it repaired "
                    "and failure text. Open Codex sessions keep the old version until restarted.",
        invoke=lambda call: call.route(), example={},
        summary=lambda args, target: "update Codex (brew cask or a checked npm install), then check and repair its helpers",
    ),
    ra.RouteTool(
        name="codex_setup_status", route="src.api.codex_helpers_routes:get_codex_setup", gate=ra.READ,
        description="Is Codex CLI installed on this computer, what shell command installs it, and are the basic and YOLO Codex launch profiles ready?",
        invoke=lambda call: call.route(call.request),
    ),
    ra.RouteTool(
        name="codex_setup_profiles", route="src.api.codex_helpers_routes:post_codex_setup_profiles", gate=ra.ARRANGE,
        description="Ensure the basic and YOLO Codex launch profiles exist when Codex CLI is installed (idempotent; changes nothing if Codex is missing).",
        invoke=lambda call: call.route(),
    ),
    ra.RouteTool(
        name="codex_install", route="src.api.codex_helpers_routes:post_codex_install", gate=ra.ACT,
        description="Open a live terminal pane to install Codex CLI (a brew cask, else npm global, else OpenAI's own curl install script), watch until done, and automatically add the basic and YOLO Codex launch profiles.",
        invoke=lambda call: call.route(call.request), example={},
        summary=lambda args, target: f"open a terminal that runs `{codex_setup.recommended_codex_install_command()}` to install Codex CLI, and set up its launch profiles",
    ),
)

READ_TOOLS, WRITE_TOOLS, UNGATED_WRITES = ra.tables(SPECS)
