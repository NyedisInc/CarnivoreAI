
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

import structlog

from src.core.agy import skill_roots
from src.core.skill_manager.roots import project_dirs
from src.core.slash_command_discovery import CommandGroup
from src.core.skill_manager.scan import scan_root
from src.core.skill_manager.types import AGY, SkillRoot
from src.core.slash_command_discovery_scan import DiscoveredCommand, read_skill_frontmatter

logger = structlog.get_logger()

AGY_COMMANDS_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "agy-slash-commands.json"


def _load_builtin_commands() -> List[dict]:
    try:
        return list(json.loads(AGY_COMMANDS_PATH.read_text(encoding="utf-8")).get("commands", []))
    except (OSError, ValueError) as exc:
        logger.error("agy_slash_commands_load_failed", path=str(AGY_COMMANDS_PATH), error=type(exc).__name__)
        return []


def _slash_disabled(skill_md: str) -> bool:
    try:
        with open(skill_md, "rb") as handle:
            text = handle.read(64 * 1024).decode("utf-8", errors="replace")
    except OSError:
        return False
    return read_skill_frontmatter(text).get("disable-slash-command") is True


_GROUPS = {"project": ("agy-project", "project skills"), "personal": ("agy-user", "your skills (agy)"),
           "cli": ("agy-user", "your skills (agy)"), "agents_home": ("agy-shared", "shared skills (codex and agy)"),
           "builtin": ("agy-bundled", "agy built-in skills")}
_ORDER = ("agy-project", "agy-user", "agy-shared", "agy-plugin", "agy-bundled")


def build_agy_command_groups(project_path: Optional[str], *, home: Path) -> List[CommandGroup]:
    groups: List[CommandGroup] = []
    builtin = _load_builtin_commands()
    if builtin:
        groups.append(CommandGroup(id="agy-builtin", label="agy commands", commands=builtin))
    if not skill_roots.agy_installed(home):
        return groups
    chain = project_dirs(project_path, home=home) if project_path else []
    sources = skill_roots.project_skill_roots(chain) + skill_roots.user_skill_roots(home)
    ranked = sorted((r for r in sources if r.kind != "plugin"), key=lambda r: r.rank) + [r for r in sources if r.kind == "plugin"]
    taken = {str(c.get("command", "")).lower() for c in builtin}
    seen_real: set = set()
    by_group: Dict[str, CommandGroup] = {}
    for root in ranked:
        real = os.path.realpath(root.path)
        if real in seen_real:
            continue
        seen_real.add(real)
        if root.kind == "plugin":
            gid, label = f"agy-plugin:{root.plugin}", f"{root.plugin} (agy plugin)"
        else:
            gid, label = _GROUPS[root.kind]
        cmd_type = {"project": "project-skill", "personal": "user-skill", "cli": "user-skill", "agents_home": "user-skill",
                    "plugin": "plugin-skill", "builtin": "bundled-skill"}[root.kind]
        scanned, _refused = scan_root(SkillRoot(gid, AGY, "personal", real))
        for skill in scanned:
            if root.kind == "builtin" and not skill_roots.builtin_skill_loaded(real, skill.folder):
                continue
            command = f"/{root.plugin}:{skill.name}" if root.kind == "plugin" else f"/{skill.name}"
            if command.lower() in taken:
                continue
            taken.add(command.lower())
            if _slash_disabled(os.path.join(skill.path, "SKILL.md")):
                continue
            by_group.setdefault(gid, CommandGroup(id=gid, label=label)).commands.append(DiscoveredCommand(
                command=command, description=skill.description, type=cmd_type, source_path=os.path.join(skill.path, "SKILL.md")))
    order = {name: i for i, name in enumerate(_ORDER)}
    groups.extend(sorted(by_group.values(), key=lambda g: order.get(g.id.split(":")[0], 9)))
    return groups
