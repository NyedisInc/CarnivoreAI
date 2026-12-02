#!/usr/bin/env python3
"""Show, and optionally apply, an upgrade merge of ``config.json``.

WHAT THIS IS FOR

``config.json`` is authoritative for agent wrappers and slash commands. On
upgrade, new defaults should arrive without overwriting anything the user has
customised. Copying the new example over the top loses his edits; leaving the
file alone withholds every new default. This does the three-way merge instead,
and refuses to resolve a genuine conflict on his behalf.

DRY RUN IS THE DEFAULT. Nothing is written without ``--apply``.

THE BASE, AND WHY THE FIRST RUN IS NOISY

A three-way merge needs to know what the defaults USED to be. That record is
kept at ``<state dir>/config-base.json`` and is rewritten on every apply. The
first time this runs there is no base, so a field that differs from the new
default is genuinely ambiguous: it could be a customisation, or the default
could have moved. Those are reported as CANNOT DETERMINE rather than guessed,
his value is kept in every case, and the ambiguity disappears from then on.

BACKUPS

``--apply`` writes a timestamped copy of the current ``config.json`` into
``<state dir>/config-backups/`` before touching anything, together with a
manifest line recording the outcome. The manifest vocabulary matches
``scripts/upgrade_lib/upgrade_rollback_common.sh``: BACKED_UP, NOT_PRESENT,
MISSING, where MISSING is fatal. A backup that silently omits declared state
is worse than no backup.

Inputs:
    --config PATH      the live config.json (default: repo config.json)
    --defaults PATH    the new defaults (default: repo config.example.json)
    --state-dir PATH   override the state directory
    --apply            write the merge (default is a dry run)
    --import PATH      additionally append new upstream items to this list
                       field, for example --import common_slash_commands
    --json             emit the plan as JSON instead of text

Outputs:
    Exit 0 - merge computed (and applied when asked) with nothing needing
             attention.
    Exit 1 - a real error: unreadable config, unwritable backup.
    Exit 2 - the merge needs a human: conflicts, upstream removals, or
             undeterminable fields. Deliberately NOT exit 0, so an upgrade
             script cannot sail past it.

Example:
    ./venv/bin/python3 scripts/config_upgrade.py
    ./venv/bin/python3 scripts/config_upgrade.py --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.core import config_writer  # noqa: E402
from src.core.config_backup.backup import BACKUP_DIRNAME, back_up_config  # noqa: E402,F401
from src.core.config_defaults import (  # noqa: E402
    effective_shipped_defaults,
    supported_keys as model_supported_keys,
)
from src.core.config_merge import (  # noqa: E402
    CANNOT_DETERMINE,
    CONFLICT,
    REMOVED_UPSTREAM,
    MergeResult,
    apply_import,
    load_json,
    merge_config,
)

BASE_FILENAME = "config-base.json"

STATE_DIR_ENV_NAMES = ("CARNIVORE_STATE_DIR", "CLOUDE_STATE_DIR", "CLOUDECODE_STATE_DIR")

OUTCOME_LABELS = {
    "unchanged": "unchanged",
    "updated_default": "NEW DEFAULT   ",
    "kept_custom": "kept yours    ",
    "added": "ADDED         ",
    CONFLICT: "CONFLICT      ",
    REMOVED_UPSTREAM: "REMOVED UPSTREAM",
    CANNOT_DETERMINE: "CANNOT DETERMINE",
}


def _data_root() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    raw = os.environ.get("XDG_DATA_HOME", "")
    return Path(raw) if raw and os.path.isabs(raw) else Path.home() / ".local" / "share"


def resolve_state_dir(override: str | None) -> Path:
    if override:
        return Path(override).expanduser()

    for name in STATE_DIR_ENV_NAMES:
        env_value = os.environ.get(name, "").strip()
        if env_value:
            return Path(env_value).expanduser()

    base = _data_root()
    current = base / "Carnivore"
    legacy = base / "CloudeCode"
    if not current.is_dir() and legacy.is_dir():
        return legacy
    return current


def write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def write_config(config_path: Path, merged: dict) -> None:
    if config_path.exists():
        config_writer.commit(config_path, lambda _fresh: merged)
    else:
        config_writer.create_if_absent(config_path, merged, file_mode=config_writer.PRIVATE_FILE_MODE)


def render_plan(result, importable_selected: dict) -> str:
    lines: list[str] = []

    if not result.had_base:
        lines.append(
            "No record of the previous defaults was found, so any field that "
            "differs from the new default is reported as CANNOT DETERMINE "
            "rather than guessed. Your value was kept in every case. Applying "
            "records a base, and this ambiguity will not recur."
        )
        lines.append("")

    changes = result.changes()
    lines.append(f"Adopting {len(changes)} new or updated default(s):")
    for decision in changes:
        lines.append(
            f"  {OUTCOME_LABELS[decision.outcome]}  {decision.path} = "
            f"{json.dumps(decision.chosen)}"
        )
    if not changes:
        lines.append("  (none)")

    attention = result.needing_attention()
    lines.append("")
    lines.append(f"Needing your attention: {len(attention)}")
    for decision in attention:
        lines.append(f"  {OUTCOME_LABELS[decision.outcome]}  {decision.path}")
        lines.append(f"      yours   : {json.dumps(decision.mine)}")
        if decision.outcome != REMOVED_UPSTREAM:
            lines.append(f"      default : {json.dumps(decision.theirs)}")
        if decision.base is not None:
            lines.append(f"      was     : {json.dumps(decision.base)}")
        lines.append(f"      {decision.note}")
    if not attention:
        lines.append("  (none)")

    if result.importable:
        lines.append("")
        lines.append(
            "New items available in list settings. These are NOT applied "
            "automatically, because appending to a list you curated is still "
            "a change you did not ask for. Use --import <path> to take them:"
        )
        for path, items in result.importable.items():
            marker = "will import" if path in importable_selected else "available"
            lines.append(f"  [{marker}] {path}: {len(items)} new item(s)")
            for item in items:
                lines.append(f"      + {json.dumps(item)}")

    return "\n".join(lines)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=str(REPO_ROOT / "config.json"))
    parser.add_argument("--defaults", default=str(REPO_ROOT / "config.example.json"))
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--import", dest="imports", action="append", default=[])
    parser.add_argument("--json", dest="as_json", action="store_true")
    return parser.parse_args(argv)


def _load_inputs(config_path: Path, defaults_path: Path, base_path: Path) -> tuple[dict, dict, dict | None] | None:
    try:
        theirs = load_json(defaults_path)
    except json.JSONDecodeError as error:
        print(f"config_upgrade: {defaults_path} is not valid JSON: {error}", file=sys.stderr)
        return None
    if theirs is None:
        print(f"config_upgrade: no defaults file at {defaults_path}", file=sys.stderr)
        return None
    try:
        mine = load_json(config_path)
    except json.JSONDecodeError as error:
        print(f"config_upgrade: {config_path} is not valid JSON: {error}", file=sys.stderr)
        print("Refusing to merge; fix or move the file first.", file=sys.stderr)
        return None
    try:
        base = load_json(base_path)
    except json.JSONDecodeError:
        base = None
    return theirs, ({} if mine is None else mine), base


def _select_imports(result: MergeResult, imports: list[str]) -> dict[str, list]:
    for path in imports:
        if path not in result.importable:
            print(
                f"config_upgrade: nothing to import for '{path}' "
                "(no new upstream items, or not a list field)",
                file=sys.stderr,
            )
    return {p: result.importable[p] for p in imports if p in result.importable}


def _print_plan(result: MergeResult, selected: dict[str, list], as_json: bool) -> None:
    if not as_json:
        print(render_plan(result, selected))
        return
    print(
        json.dumps(
            {
                "had_base": result.had_base,
                "changes": [d.__dict__ for d in result.changes()],
                "attention": [d.__dict__ for d in result.needing_attention()],
                "importable": result.importable,
            },
            indent=2,
            default=str,
        )
    )


def _write_upgrade(config_path: Path, state_dir: Path, base_path: Path, merged: dict, effective_theirs: dict) -> int:
    try:
        backup_target, outcome = back_up_config(config_path, state_dir)
    except (OSError, RuntimeError) as error:
        print(f"config_upgrade: backup failed: {error}", file=sys.stderr)
        return 1

    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        write_config(config_path, merged)
        write_json_atomic(base_path, effective_theirs)
    except (OSError, ValueError) as error:
        print(f"config_upgrade: write failed: {error}", file=sys.stderr)
        return 1

    print("")
    print(f"Wrote {config_path}")
    print(f"Backup: {outcome} {backup_target}")
    print(f"Recorded base: {base_path}")
    return 0


def _print_attention(attention: list) -> None:
    if attention:
        print("")
        print(
            f"{len(attention)} field(s) still need your attention. Your values "
            "were kept in every one of them; nothing was auto-merged."
        )


def _merge_against_model(theirs: dict, mine: dict, base: dict | None) -> tuple[MergeResult, dict]:
    effective_theirs = effective_shipped_defaults(theirs, mine)
    result = merge_config(
        mine,
        effective_theirs,
        base,
        supported_keys=model_supported_keys(),
        stale_roots=frozenset(k for k in effective_theirs if k not in theirs),
    )
    return result, effective_theirs


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    config_path = Path(args.config).expanduser()
    defaults_path = Path(args.defaults).expanduser()
    state_dir = resolve_state_dir(args.state_dir)
    base_path = state_dir / BASE_FILENAME

    loaded = _load_inputs(config_path, defaults_path, base_path)
    if loaded is None:
        return 1
    theirs, mine, base = loaded

    result, effective_theirs = _merge_against_model(theirs, mine, base)

    selected = _select_imports(result, args.imports)
    merged = result.merged
    for path, items in selected.items():
        merged = apply_import(merged, path, items)
    _print_plan(result, selected, args.as_json)

    attention = result.needing_attention()
    if not args.apply:
        print("")
        print("Dry run. Nothing was written. Re-run with --apply to write it.")
        return 2 if attention else 0

    status = _write_upgrade(config_path, state_dir, base_path, merged, effective_theirs)
    if status:
        return status
    _print_attention(attention)
    return 2 if attention else 0


if __name__ == "__main__":
    raise SystemExit(main())
