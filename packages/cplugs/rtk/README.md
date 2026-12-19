# RTK Token Optimizer (`carnivore/rtk`)

One-click installer and harness connector for [RTK (Rust Token Killer)](https://github.com/rtk-ai/rtk).

## What it does

- Installs `rtk` from `rtk-ai/rtk` via Homebrew (`brew install rtk`) or Cargo (`cargo install --git https://github.com/rtk-ai/rtk --locked`).
- Wires `PreToolUse` / `BeforeTool` hooks across all four supported harnesses in one click:
  - **Claude Code** (`~/.claude/settings.json` + `~/.claude/RTK.md`, plus `RTK.md` symlinks into every Carnivore Claude account under `~/.carnivore/accounts/`).
  - **Codex / ChatGPT** (`~/.codex/hooks.json`, `~/.codex/RTK.md`, `~/.codex/AGENTS.md`, plus standalone Carnivore Codex account `hooks.json` files).
  - **Google Antigravity** (`~/.gemini/config/plugins/rtk/`).
  - **Gemini CLI** (`~/.gemini/settings.json`, `~/.gemini/hooks/rtk-hook-gemini.sh`, `~/.gemini/GEMINI.md`).
- Displays live token savings from `rtk gain` and supports clean 1-click disconnect per harness or across all harnesses without touching existing user hooks.
