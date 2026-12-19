
from __future__ import annotations

import contextlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import config_routes, skills_command_routes, skills_manager_routes
from src.api.auth import require_auth
from src.config import settings
from src.core import slash_command_discovery as scd
from src.core.account_switch.pane_account import PaneProfile
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from tests.helpers.catalog_app import StateOnlySettings, register_projects
from tests.skill_manager.test_command_center import SpyLedger, col


def skill(root: Path, folder: str, description: str = "does a thing") -> None:
    directory = root / folder
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(f"---\nname: {folder}\ndescription: {description}\n---\nbody\n", encoding="utf-8")


def seed_agy(home: Path) -> None:
    gem = home / ".gemini"
    skill(gem / "config" / "skills", "mine")
    skill(gem / "config" / "skills", "clash", "personal copy")
    skill(gem / "config" / "plugins" / "on-plug" / "skills", "plug-skill")
    skill(gem / "config" / "plugins" / "off-plug" / "skills", "hidden-skill")
    (gem / "config" / "config.json").write_text(json.dumps({"plugins": {"off-plug": {"enabled": False}}}), encoding="utf-8")
    skill(gem / "antigravity-cli" / "builtin" / "skills", "automation")
    skill(gem / "antigravity-cli" / "builtin" / "skills", "clash", "builtin copy")


class Manager:

    def __init__(self, rows: Dict[str, SimpleNamespace]) -> None:
        self.rows = rows

    async def get_session_info(self, session_id: Optional[str] = None):
        return self.rows.get(session_id)

    def tmux_socket_name(self) -> str:
        return "t"


def row(family: str, agent_type: str, cwd: Path) -> SimpleNamespace:
    session = SimpleNamespace(working_dir=str(cwd), agent_type=agent_type, created_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    return SimpleNamespace(agent_family=family, agent_type=agent_type, tmux_session="cloude_x", session=session)


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(scd, "CLAUDE_HOME", home / ".claude")
    seed_agy(home)
    skill(home / ".claude" / "skills", "claude-only")
    project = tmp_path / "proj"
    (project / ".git").mkdir(parents=True)
    skill(project / ".agents" / "skills", "shared-one")
    skill(project / ".agents" / "skills", "clash", "project copy")
    skill(project / "_agents" / "skills", "agy-only")
    skill(project / ".claude" / "skills", "claude-proj")
    state = tmp_path / "state"
    state.mkdir()
    ensure_db_migrated(state)
    register_projects(state, [project])
    with contextlib.closing(connect(db_path_for(state))) as conn:
        conn.commit()
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(skills_manager_routes.settings, "auth_config_file", str(config))
    profiles = ({"id": "agy-main", "agent": {"process": "agy", "rules": "agy"}}, {"id": "other-cli", "agent": {"process": "hermes"}})
    monkeypatch.setattr(type(settings), "get_launch_profiles", lambda self: profiles)

    async def fake_pane(socket: str, tmux_name: str, variable: str) -> PaneProfile:
        return PaneProfile(readable=True, value=None)

    monkeypatch.setattr(skills_manager_routes, "read_pane_profile", fake_pane)
    app = FastAPI()
    for router in (skills_manager_routes.router, skills_command_routes.router, config_routes.router):
        app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    app.state.session_manager = Manager({
        "ses_agy": row("custom", "agy-main", project),
        "ses_hermes": row("custom", "other-cli", project),
        "ses_claude": row("claude", "claude", project),
    })
    app.state.services = SimpleNamespace(
        clock=SimpleNamespace(now=lambda: 1_790_000_000.0), settings_reader=StateOnlySettings(state), catalog=SimpleNamespace(
            ledger=SpyLedger, index_cache=SimpleNamespace(get=_none)),
    )
    SpyLedger.opened = 0
    return SimpleNamespace(client=TestClient(app), home=home, project=project, state=state)


async def _none() -> None:
    return None


def test_inventory_lists_agy_roots_read_only_and_shares_agents_dir(world):
    body = world.client.get("/api/v1/skills", params={"project_path": str(world.project)}).json()
    locs = [loc for group in body["skills"] for loc in group["locations"]]
    agy = {(loc["name"], loc["scope"]) for loc in locs if loc["harness"] == "agy"}
    assert {("mine", "personal"), ("plug-skill", "plugin"), ("automation", "system"), ("agy-only", "project")} <= agy
    assert not any(loc["name"] == "hidden-skill" for loc in locs)
    assert all(loc["toggle"]["kind"] == "none" for loc in locs if loc["harness"] == "agy")
    assert all(loc["read_only"] for loc in locs if loc["harness"] == "agy" and loc["scope"] in ("plugin", "system"))
    shared = [loc for loc in locs if loc["name"] == "shared-one"]
    assert len(shared) == 1 and shared[0]["harness"] == "codex" and shared[0]["shared_with"] == ["agy"]
    clash = {(loc["harness"], loc["scope"]): loc for loc in locs if loc["name"] == "clash"}
    assert clash[("codex", "project")]["shadowed_by"] is None
    assert clash[("agy", "personal")]["shadowed_by"] == clash[("codex", "project")]["location_id"]
    assert clash[("agy", "system")]["not_loaded"] is True and clash[("agy", "system")]["shadowed_by"] is None


def test_no_agy_home_means_no_agy_root_and_no_shared_mark(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    from src.core.skill_manager.inventory import build_inventory
    from src.core.skill_manager.roots import known_profiles
    project = tmp_path / "p"
    (project / ".git").mkdir(parents=True)
    skill(project / ".agents" / "skills", "x")
    inv = build_inventory(
        profiles=known_profiles([], home=home, managed_root=str(tmp_path / "m")), profile_id=None, project_path=str(project),
        home=home, codex_home=home / ".codex", ledger_rows=(), targets_for=lambda _i: (), update_check=lambda _r: False,
        plugin_scope=dict,
    )
    assert not any(r["harness"] == "agy" for r in inv["roots"])
    assert all(not loc["shared_with"] for g in inv["skills"] for loc in g["locations"])


def test_command_center_agy_columns(world):
    body = world.client.get("/api/v1/skills/command-center").json()
    personal = col(body, "all projects (agy)", "agy")
    assert personal["writable"] and personal["scope"] == "personal"
    assert not col(body, "agy builtin", "agy")["writable"]
    assert col(body, "on-plug (agy plugin)", "agy")["readonly_reason"] == "plugin_skills"
    assert not any(c["label"] == "off-plug (agy plugin)" for c in body["columns"])
    project_cols = [c for c in body["columns"] if c["label"] == "project-0"]
    assert [c["harness"] for c in project_cols].count("codex") == 1
    (codex,) = [c for c in project_cols if c["harness"] == "codex"]
    assert codex["shared_with"] == ["agy"]
    assert [c["harness"] for c in project_cols if c["harness"] == "agy"] == ["agy"]
    assert not any("shared_with" in c and c["shared_with"] for c in body["columns"] if c["harness"] == "claude")


def test_copy_into_agy_personal_refuses_a_symlinked_target_like_the_others(world):
    body = world.client.get("/api/v1/skills/command-center").json()
    src_col = col(body, "all projects (claude)", "claude")
    row_ = next(r for r in body["rows"] if r["name"] == "claude-only")
    cell = row_["cells"][src_col["column_id"]][0]
    target = col(body, "all projects (agy)", "agy")
    plan = {"source_location_id": cell["location_id"], "source_column_id": src_col["column_id"],
            "targets": [{"column_id": target["column_id"], "replace": False}]}
    dry = world.client.post("/api/v1/skills/copy", json={**plan, "dry_run": True}).json()
    assert dry["results"][0]["status"] == "would_copy"
    real = world.client.post("/api/v1/skills/copy", json={
        **plan, "dry_run": False, "generation": dry["generation"], "source_digest": dry["source"]["source_digest"]}).json()
    assert real["results"][0]["status"] == "copied"
    assert (world.home / ".gemini" / "config" / "skills" / "claude-only" / "SKILL.md").is_file()
    (world.home / ".gemini" / "config" / "skills" / "elsewhere").symlink_to(world.project, target_is_directory=True)
    skill(world.home / ".claude" / "skills", "elsewhere")
    body = world.client.get("/api/v1/skills/command-center").json()
    cell = next(c for r in body["rows"] if r["name"] == "elsewhere" for c in r["cells"][src_col["column_id"]])
    out = world.client.post("/api/v1/skills/copy", json={
        "source_location_id": cell["location_id"], "source_column_id": src_col["column_id"],
        "targets": [{"column_id": col(body, "all projects (agy)", "agy")["column_id"], "replace": True}], "dry_run": True}).json()
    assert out["results"][0]["status"] == "refused" and out["results"][0]["code"] == "target_unsafe"


def test_session_skills_for_an_agy_row(world):
    body = world.client.get("/api/v1/sessions/ses_agy/skills").json()
    assert body["state"] == "ok" and body["family"] == "agy" and body["restart_required"] is None
    names = {}
    for s in body["skills"]:
        names.setdefault(s["name"], []).append(s)
    assert {"mine", "plug-skill", "automation", "shared-one", "agy-only"} <= set(names)
    assert "claude-only" not in names and "claude-proj" not in names and "hidden-skill" not in names
    assert all(s["state"] == "on" for s in body["skills"])
    seen = [s for s in names["clash"] if s["model_sees"]]
    assert len(seen) == 1 and seen[0]["scope"] == "project"
    assert {s["reason"] for s in names["clash"] if not s["model_sees"]} == {"shadowed"}
    other = world.client.get("/api/v1/sessions/ses_hermes/skills").json()
    assert other["state"] == "unsupported"


def test_claude_session_list_is_unchanged_by_agy(world):
    body = world.client.get("/api/v1/sessions/ses_claude/skills").json()
    assert body["family"] == "claude" and body["restart_required"] is False
    assert {s["name"] for s in body["skills"]} == {"claude-only", "claude-proj"}


def test_palette_is_agys_for_an_agy_profile_and_unchanged_otherwise(world):
    url = "/api/v1/config/slash-commands"
    agy = world.client.get(url, params={"project_path": str(world.project), "agent_type": "agy-main"}).json()["groups"]
    ids = [g["id"] for g in agy]
    assert ids[0] == "agy-builtin" and "agy-project" in ids and "agy-user" in ids and "agy-plugin:on-plug" in ids and "agy-bundled" in ids
    commands = {c["command"] for g in agy for c in g["commands"]}
    assert {"/rename", "/clear", "/mine", "/on-plug:plug-skill", "/automation", "/shared-one", "/agy-only"} <= commands
    assert "/claude-only" not in commands and "/hidden-skill" not in commands and "/plug-skill" not in commands and "/compact" in commands
    assert [c["command"] for g in agy for c in g["commands"]].count("/clash") == 1
    plain = world.client.get(url, params={"project_path": str(world.project)}).json()
    for agent_type in ("claude", "other-cli", "nonsense"):
        same = world.client.get(url, params={"project_path": str(world.project), "agent_type": agent_type}).json()
        assert same == plain
    assert "agy-builtin" not in [g["id"] for g in plain["groups"]]
    assert "/claude-only" in {c["command"] for g in plain["groups"] for c in g["commands"]}


def test_agy_commands_come_from_the_shipped_reference():
    from src.core.agy.slash_commands import _load_builtin_commands
    cmds = _load_builtin_commands()
    names = {c["command"] for c in cmds}
    assert {"/rename", "/skills", "/plugin", "/resume"} <= names and "/codesearch" not in names
    assert all(c["alias_of"] in names for c in cmds if c["alias_of"])




def names_of(groups) -> list:
    return [c.command if hasattr(c, "command") else c["command"] for g in groups for c in g.commands]


def command_of(groups, name: str):
    (found,) = [c for g in groups if g.id != "agy-builtin" for c in g.commands if c.command == name]
    return found


def inventory_for(home: Path, project: Path) -> dict:
    from src.core.skill_manager.inventory import build_inventory
    from src.core.skill_manager.roots import known_profiles
    return build_inventory(
        profiles=known_profiles([], home=home, managed_root=str(home.parent / "m")), profile_id=None, project_path=str(project),
        home=home, codex_home=home / ".codex", ledger_rows=(), targets_for=lambda _i: (), update_check=lambda _r: False, plugin_scope=dict)


def seen_by_page(inv: dict, name: str):
    live = [loc for g in inv["skills"] for loc in g["locations"] if loc["name"] == name and loc["shadowed_by"] is None]
    return live


def test_agents_home_and_the_two_cli_folders_are_read_and_ranked(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    gem = home / ".gemini"
    skill(gem / "config" / "skills", "everywhere", "personal copy")
    skill(home / ".agents" / "skills", "everywhere", "agents copy")
    skill(gem / "skills", "everywhere", "gemini skills copy")
    skill(gem / "antigravity-cli" / "skills", "everywhere", "cli copy")
    skill(home / ".agents" / "skills", "only-agents")
    project = tmp_path / "p"
    (project / ".git").mkdir(parents=True)
    skill(project / ".agents" / "skills", "everywhere", "project copy")
    inv = inventory_for(home, project)
    agents_roots = [r for r in inv["roots"] if r["path"] == str((home / ".agents" / "skills").resolve())]
    assert len(agents_roots) == 1 and agents_roots[0]["harness"] == "codex" and agents_roots[0]["shared_with"] == ("agy",)
    every = {loc["description"]: loc for g in inv["skills"] for loc in g["locations"] if loc["name"] == "everywhere"}
    winner = every["cli copy"]
    assert winner["shadowed_by"] is None
    for lost in ("gemini skills copy", "personal copy"):
        assert every[lost]["shadowed_by"] == winner["location_id"]
    for shared in ("project copy", "agents copy"):
        assert every[shared]["shadowed_by"] is None
    assert not any(loc["name"] == "only-agents" and loc["harness"] == "agy" for g in inv["skills"] for loc in g["locations"])
    palette = names_of(build_agy_command_groups_for(str(project), home))
    assert palette.count("/everywhere") == 1 and "/only-agents" in palette
    everywhere = command_of(build_agy_command_groups_for(str(project), home), "/everywhere")
    assert everywhere.description == "cli copy"


def build_agy_command_groups_for(project: str, home: Path):
    from src.core.agy.slash_commands import build_agy_command_groups
    return build_agy_command_groups(project, home=home)


def test_nearest_project_folder_wins_on_the_page_and_in_the_picker(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    (home / ".gemini" / "config").mkdir(parents=True)
    repo = tmp_path / "repo"
    sub = repo / "pkg" / "app"
    (repo / ".git").mkdir(parents=True)
    sub.mkdir(parents=True)
    skill(repo / "_agents" / "skills", "twin", "far copy")
    skill(sub / ".agent" / "skills", "twin", "near copy")
    inv = inventory_for(home, sub)
    (winner,) = [loc for loc in seen_by_page(inv, "twin") if loc["harness"] == "agy"]
    assert winner["description"] == "near copy"
    cmd = command_of(build_agy_command_groups_for(str(sub), home), "/twin")
    assert cmd.description == "near copy"


def test_a_linked_agent_folder_is_one_root_and_no_agy_action_reaches_another_harnesss_copy(world):
    link_project = world.project.parent / "linked"
    (link_project / ".git").mkdir(parents=True)
    skill(link_project / ".agents" / "skills", "codex-copy")
    (link_project / ".agent").symlink_to(link_project / ".agents", target_is_directory=True)
    inv = inventory_for(world.home, link_project)
    real = str((link_project / ".agents" / "skills").resolve())
    at_real = [r for r in inv["roots"] if r["path"] == real]
    assert len(at_real) == 1 and at_real[0]["harness"] == "codex" and at_real[0]["shared_with"] == ("agy",)
    owned = {r["path"] for r in inv["roots"] if r["harness"] != "agy"}
    for g in inv["skills"]:
        for loc in g["locations"]:
            if loc["harness"] == "agy":
                import os
                assert os.path.realpath(os.path.dirname(loc["path"])) not in owned, loc["path"]
    state = world.state
    from tests.helpers.catalog_app import register_projects
    register_projects(state, [link_project])
    body = world.client.get("/api/v1/skills/command-center").json()
    labels = [c for c in body["columns"] if c["path"] == real]
    assert len(labels) == 1 and labels[0]["harness"] == "codex" and labels[0]["shared_with"] == ["agy"]


def test_an_agy_personal_folder_linked_to_claudes_is_claudes_one_column(world):
    import shutil
    personal = world.home / ".gemini" / "config" / "skills"
    shutil.rmtree(personal)
    personal.symlink_to(world.home / ".claude" / "skills", target_is_directory=True)
    body = world.client.get("/api/v1/skills/command-center").json()
    claude_real = str((world.home / ".claude" / "skills").resolve())
    cols = [c for c in body["columns"] if c["path"] == claude_real]
    assert len(cols) == 1 and cols[0]["harness"] == "claude" and cols[0]["shared_with"] == ["agy"]
    assert not any(c["harness"] == "agy" and c["scope"] == "personal" and c["path"] == claude_real for c in body["columns"])


def test_picker_uses_the_pages_scan_plugin_form_and_skips_what_agy_hides(world):
    mine = world.home / ".gemini" / "config" / "skills"
    skill(mine / "mine" / "examples", "nested-example")
    hidden = mine / "hidden-cmd"
    hidden.mkdir()
    (hidden / "SKILL.md").write_text("---\nname: hidden-cmd\ndescription: d\ndisable-slash-command: true\n---\nx\n", encoding="utf-8")
    target = world.home / "elsewhere"
    skill(target, "linked-one")
    (mine / "linked-one").symlink_to(target / "linked-one", target_is_directory=True)
    skill(world.home / ".gemini" / "antigravity-cli" / "builtin" / "skills", "plugin")
    cmds = names_of(build_agy_command_groups_for(str(world.project), world.home))
    assert "/nested-example" not in cmds and "/hidden-cmd" not in cmds and "/linked-one" in cmds
    assert "/on-plug:plug-skill" in cmds and "/plug-skill" not in cmds
    assert cmds.count("/plugin") == 1
    inv = inventory_for(world.home, world.project)
    page = {loc["name"] for g in inv["skills"] for loc in g["locations"] if loc["harness"] == "agy"}
    assert "linked-one" in page and "nested-example" not in page


def test_census_has_no_fires_for_an_agy_only_skill(world):
    from src.core.skill_manager.census import build_census
    inv = inventory_for(world.home, world.project)
    rows = {r["name"]: r for r in build_census(inv, {"claude-only": [0, 0, 0], "mine": [0, 0, 0]})["skills"]}
    assert rows["mine"]["fires"] is None
    assert rows["claude-only"]["fires"] == {"d7": 0, "d30": 0, "d90": 0}


def test_copy_through_a_linked_gemini_is_refused(world, tmp_path):
    real_gem = tmp_path / "real-gem"
    (world.home / ".gemini").rename(real_gem)
    (world.home / ".gemini").symlink_to(real_gem, target_is_directory=True)
    body = world.client.get("/api/v1/skills/command-center").json()
    src = col(body, "all projects (claude)", "claude")
    cell = next(c for r in body["rows"] if r["name"] == "claude-only" for c in r["cells"][src["column_id"]])
    plan = {"source_location_id": cell["location_id"], "source_column_id": src["column_id"], "dry_run": True,
            "targets": [{"column_id": col(body, "all projects (agy)", "agy")["column_id"], "replace": False}]}
    out = world.client.post("/api/v1/skills/copy", json=plan).json()
    assert out["results"][0]["status"] == "refused" and out["results"][0]["code"] == "linked_folder"
    assert not (real_gem / "config" / "skills" / "claude-only").exists()


def test_personal_agy_column_is_writable_only_where_a_copy_can_succeed(tmp_path, monkeypatch):
    home = tmp_path / "h"
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    from src.core.skill_manager.command_center import _agy_personal_columns
    (personal,) = [c for c in _agy_personal_columns(home) if c["scope"] == "personal"]
    assert personal["writable"] is False and personal["readonly_reason"] == "agy_home_missing"
    (home / ".gemini" / "config").mkdir()
    (personal,) = [c for c in _agy_personal_columns(home) if c["scope"] == "personal"]
    assert personal["writable"] is True


def test_the_sweeper_reaps_only_carnivores_trash_beside_agys_skills_folders(tmp_path):
    import os
    import time
    from src.core.skills.sweeper import SkillSweeper, TRASH_TTL_SECONDS
    home = tmp_path / "h"
    trash = home / ".gemini" / "config" / ".carnivore-trash"
    (trash / "old-skill-20260101").mkdir(parents=True)
    (trash / "fresh-skill").mkdir()
    old = time.time() - TRASH_TTL_SECONDS - 100
    os.utime(trash / "old-skill-20260101", (old, old))
    keep = home / ".gemini" / "config" / "skills" / "mine"
    keep.mkdir(parents=True)
    other = home / ".gemini" / "antigravity-cli" / "brain" / "stale"
    other.mkdir(parents=True)
    os.utime(other, (old, old))
    roots = SimpleNamespace(
        staging_dir=lambda: tmp_path / "staging", targets_for=lambda *a: (), legacy_targets_for=lambda *a: (),
        trash_dir=lambda *a: tmp_path / "none")
    SkillSweeper(install_roots=roots)._sweep_once()
    assert (trash / "old-skill-20260101").exists()
    SkillSweeper(install_roots=roots, agy_home=home)._sweep_once()
    assert not (trash / "old-skill-20260101").exists() and (trash / "fresh-skill").exists()
    assert keep.exists() and other.exists()




def link_cases(world, tmp_path):
    out = []
    other = tmp_path / "other-project"
    skill(other / ".agents" / "skills", "victim-1")
    p1 = tmp_path / "p1"
    (p1 / ".git").mkdir(parents=True)
    (p1 / ".agent").symlink_to(other / ".agents", target_is_directory=True)
    out.append((p1, "victim-1"))
    tool = tmp_path / "codex-tool"
    skill(tool / "skills", "victim-2")
    p2 = tmp_path / "p2"
    (p2 / ".git").mkdir(parents=True)
    (p2 / "_agent").symlink_to(tool, target_is_directory=True)
    out.append((p2, "victim-2"))
    return out


def agy_locations(inv: dict, name: str) -> list:
    roots = {r["root_key"]: r for r in inv["roots"]}
    return [(loc, roots[loc["root_key"]]) for g in inv["skills"] for loc in g["locations"] if loc["name"] == name and loc["harness"] == "agy"]


def test_no_agy_action_reaches_a_copy_through_a_linked_parent_folder(world, tmp_path):
    from src.core.skill_manager.local_skill_md import resolve_skill_md
    from src.core.skill_manager.overrides_apply import apply_override  # noqa: F401
    from src.core.skill_manager.remove import remove_location
    from src.core.skill_manager.skill_md_edit import target_path
    from src.core.skill_manager.types import OverrideError
    from tests.helpers.catalog_app import register_projects
    for project, victim in link_cases(world, tmp_path):
        inv = inventory_for(world.home, project)
        found = agy_locations(inv, victim)
        assert found, f"the agy row for {victim} is listed (read only), not hidden"
        for loc, root in found:
            assert root["linked_parent"] is True and loc["linked_parent"] is True, victim
            resolve_skill_md(loc, root)
            for action in (lambda: remove_location(loc, root, "20260101T000000Z"), lambda: target_path(loc, root, write=True)):
                with pytest.raises(OverrideError) as refused:
                    action()
                assert refused.value.code == "linked_parent"
                assert "reached through a link" in refused.value.detail
        assert (tmp_path / "other-project" / ".agents" / "skills" / "victim-1").exists() or victim != "victim-1"
        register_projects(world.state, [project])
    body = world.client.get("/api/v1/skills/command-center").json()
    linked_cols = [c for c in body["columns"] if c["harness"] == "agy" and c["scope"] == "project" and any(c["leaf"].startswith(str(tmp_path / n) + "/") for n in ("p1", "p2"))]
    assert len(linked_cols) == 2
    for col_ in body["columns"]:
        if col_["harness"] == "agy" and col_["scope"] == "project" and any(col_["leaf"].startswith(str(tmp_path / n) + "/") for n in ("p1", "p2")):
            assert col_["writable"] is False and col_["readonly_reason"] == "linked_folder", col_["path"]
    put = world.client.put("/api/v1/skills/overrides", json={"harness": "agy", "file": "user", "skill": "mine", "state": "off"})
    assert put.status_code >= 400, "agy has no toggle to write"


def test_a_linked_gemini_parent_makes_the_personal_agy_roots_read_only_but_linked_ancestors_of_home_do_not(world, tmp_path):
    from src.core.skill_manager.remove import remove_location
    from src.core.skill_manager.types import OverrideError
    profile = tmp_path / "other-profile"
    skill(profile / "skills", "profile-skill")
    cli = world.home / ".gemini" / "antigravity-cli"
    import shutil
    shutil.rmtree(cli, ignore_errors=True)
    cli.symlink_to(profile, target_is_directory=True)
    inv = inventory_for(world.home, world.project)
    found = agy_locations(inv, "profile-skill")
    assert found and all(root["linked_parent"] for _, root in found)
    with pytest.raises(OverrideError) as refused:
        remove_location(found[0][0], found[0][1], "20260101T000000Z")
    assert refused.value.code == "linked_parent"
    real_home = tmp_path / "real-home"
    skill(real_home / ".gemini" / "config" / "skills", "ok-skill")
    (real_home / ".claude" / "skills").mkdir(parents=True)
    ancestor = tmp_path / "ancestor-link"
    ancestor.symlink_to(tmp_path, target_is_directory=True)
    via = ancestor / "real-home"
    inv2 = inventory_for(via, world.project)
    ok = agy_locations(inv2, "ok-skill")
    assert ok and not any(root["linked_parent"] or root["is_symlink"] for _, root in ok)


def test_ownership_is_compared_by_device_and_inode_not_spelling(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    (home / ".gemini" / "config").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "pc"
    (project / ".git").mkdir(parents=True)
    skill(project / ".agents" / "skills", "codex-copy")
    (project / ".agent").symlink_to(project / ".AGENTS", target_is_directory=True)
    if not (project / ".AGENTS").exists():
        pytest.skip("a case-sensitive disk: .AGENTS is a different folder")
    inv = inventory_for(home, project)
    assert not [1 for _, _root in agy_locations(inv, "codex-copy")]
    assert len([r for r in inv["roots"] if r["harness"] == "codex" and r["path"].endswith("skills") and "pc" in r["path"]]) == 1


def test_a_merged_root_keeps_the_best_rank(tmp_path, monkeypatch):
    from src.core.agy.skill_roots import RANK_CLI
    from src.core.skill_manager.roots import enumerate_roots, known_profiles, profile_groups
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    skill(home / ".gemini" / "config" / "skills", "x")
    (home / ".gemini" / "skills").symlink_to(home / ".gemini" / "config" / "skills", target_is_directory=True)
    group = profile_groups(known_profiles([], home=home, managed_root=str(tmp_path / "m")))[0]
    roots = enumerate_roots(group=group, project_path=None, home=home, codex_home=home / ".codex", plugin_scope=dict)
    real = str((home / ".gemini" / "config" / "skills").resolve())
    (merged,) = [r for r in roots if r.path == real]
    assert merged.agy_rank == RANK_CLI + 1


def test_the_session_list_works_out_the_agy_winner_from_the_rank_not_the_inherited_mark(world):
    body = world.client.get("/api/v1/sessions/ses_agy/skills").json()
    clash = [s for s in body["skills"] if s["name"] == "clash"]
    seen = [s for s in clash if s["model_sees"]]
    assert len(seen) == 1 and seen[0]["scope"] == "project"
    assert all(s["tokens_est"] == 0 for s in clash if not s["model_sees"])
    assert body["budget_tokens_est"] == sum(s["tokens_est"] for s in body["skills"])


def test_the_inherited_claude_shadow_mark_is_ignored_for_an_agy_session(tmp_path, monkeypatch):
    from src.core.skill_manager.session_resolver import resolve_session_skills
    home = tmp_path / "home"
    skill(home / ".claude" / "skills", "dup", "claude personal")
    skill(home / ".gemini" / "config" / "skills", "dup", "agy personal")
    project = tmp_path / "pj"
    skill(project / ".claude" / "skills", "dup", "project copy")
    (project / ".git").mkdir(parents=True)
    (project / ".agent").symlink_to(project / ".claude", target_is_directory=True)
    monkeypatch.setenv("HOME", str(home))
    out = resolve_session_skills(family="agy", config_dir=None, codex_home=home / ".codex", working_dir=str(project), started=None, home=home, plugin_scope=dict)
    dup = [s for s in out["skills"] if s["name"] == "dup"]
    assert len(dup) == 2
    (winner,) = [s for s in dup if s["model_sees"]]
    assert winner["scope"] == "project" and winner["shadowed_by"] is None
    assert [s["tokens_est"] for s in dup if not s["model_sees"]] == [0]


def test_the_sweeper_never_reaches_through_a_linked_gemini(tmp_path):
    import os
    import time
    from src.core.skills.sweeper import TRASH_TTL_SECONDS, agy_trashes
    home = tmp_path / "h"
    home.mkdir()
    real = tmp_path / "real-gem"
    trash = real / "config" / ".carnivore-trash"
    (trash / "old").mkdir(parents=True)
    (real / "config" / "skills").mkdir()
    old = time.time() - TRASH_TTL_SECONDS - 100
    os.utime(trash / "old", (old, old))
    (home / ".gemini").symlink_to(real, target_is_directory=True)
    assert agy_trashes(home) == []


def test_a_hidden_winner_still_holds_its_name(world):
    top = world.home / ".gemini" / "antigravity-cli" / "skills" / "twin"
    top.mkdir(parents=True)
    (top / "SKILL.md").write_text("---\nname: twin\ndescription: hidden winner\ndisable-slash-command: true\n---\nx\n", encoding="utf-8")
    skill(world.home / ".gemini" / "config" / "skills", "twin", "lower copy")
    assert "/twin" not in names_of(build_agy_command_groups_for(str(world.project), world.home))


def test_a_linked_gemini_still_lets_the_skills_be_read_and_listed(world, tmp_path):
    from src.core.skill_manager.local_skill_md import read_location_skill_md_hashed
    real_gem = tmp_path / "real-gem"
    (world.home / ".gemini").rename(real_gem)
    (world.home / ".gemini").symlink_to(real_gem, target_is_directory=True)
    inv = inventory_for(world.home, world.project)
    ((loc, root),) = agy_locations(inv, "mine")
    assert root["linked_parent"] is True and loc["read_only"] is False
    body, _truncated, _size, _sha = read_location_skill_md_hashed(loc, root)
    assert "name: mine" in body
    names = {s["name"] for s in world.client.get("/api/v1/sessions/ses_agy/skills").json()["skills"]}
    assert "mine" in names


def test_a_link_on_the_skills_folder_itself_still_blocks_reading(world, tmp_path):
    import shutil
    from src.core.skill_manager.local_skill_md import resolve_skill_md
    from src.core.skill_manager.types import OverrideError
    personal = world.home / ".gemini" / "config" / "skills"
    target = tmp_path / "elsewhere-skills"
    shutil.move(str(personal), str(target))
    personal.symlink_to(target, target_is_directory=True)
    inv = inventory_for(world.home, world.project)
    ((loc, root),) = agy_locations(inv, "mine")
    assert root["is_symlink"] is True
    with pytest.raises(OverrideError):
        resolve_skill_md(loc, root)


def test_a_clean_spelling_wins_over_a_linked_one_of_the_same_folder(tmp_path, monkeypatch):
    from src.core.skill_manager.roots import enumerate_roots, known_profiles, profile_groups
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    (home / ".gemini" / "config").mkdir(parents=True)
    skill(home / "stash" / "skills", "x")
    (home / ".gemini" / "skills").symlink_to(home / "stash" / "skills", target_is_directory=True)
    project = tmp_path / "pj"
    (project / ".git").mkdir(parents=True)
    (project / "_agents").symlink_to(home / "stash", target_is_directory=True)
    group = profile_groups(known_profiles([], home=home, managed_root=str(tmp_path / "m")))[0]
    roots = enumerate_roots(group=group, project_path=str(project), home=home, codex_home=home / ".codex", plugin_scope=dict)
    real = str((home / "stash" / "skills").resolve())
    (merged,) = [r for r in roots if r.path == real and r.harness == "agy"]
    assert merged.linked_parent is True
    clean = tmp_path / "pj2"
    (clean / ".git").mkdir(parents=True)
    skill(clean / "_agents" / "skills", "y")
    (clean / ".agent").symlink_to(clean / "_agents", target_is_directory=True)
    roots2 = enumerate_roots(group=group, project_path=str(clean), home=home, codex_home=home / ".codex", plugin_scope=dict)
    (kept,) = [r for r in roots2 if r.path == str((clean / "_agents" / "skills").resolve()) and r.harness == "agy"]
    assert kept.linked_parent is False




def seed_builtins(home: Path) -> None:
    base = home / ".gemini" / "antigravity-cli" / "builtin"
    skill(base / "skills", "run-workflow", "loaded builtin")
    skill(base / "skills", "generative_ui", "unloaded builtin")
    skill(base / "skills", "document_deliverables", "builtin copy, not loaded")
    skill(base / "contrib" / "skills", "document_deliverables", "contrib copy, loaded")


def test_only_built_in_skills_agy_loads_reach_the_picker_the_session_list_and_the_page(world):
    seed_builtins(world.home)
    cmds = names_of(build_agy_command_groups_for(str(world.project), world.home))
    assert "/run-workflow" in cmds and "/generative_ui" not in cmds
    (doc,) = [c for g in build_agy_command_groups_for(str(world.project), world.home) if g.id != "agy-builtin" for c in g.commands if c.command == "/document_deliverables"]
    assert doc.description == "contrib copy, loaded"
    body = world.client.get("/api/v1/sessions/ses_agy/skills").json()
    names = [s["name"] for s in body["skills"]]
    assert "run-workflow" in names and "generative_ui" not in names
    assert names.count("document_deliverables") == 1
    (doc_row,) = [s for s in body["skills"] if s["name"] == "document_deliverables"]
    assert doc_row["model_sees"] is True and doc_row["shadowed_by"] is None
    assert body["budget_tokens_est"] == sum(s["tokens_est"] for s in body["skills"])
    inv = inventory_for(world.home, world.project)
    flags = {(loc["name"], loc["description"]): loc["not_loaded"] for g in inv["skills"] for loc in g["locations"] if loc["harness"] == "agy"}
    assert flags[("generative_ui", "unloaded builtin")] is True
    assert flags[("run-workflow", "loaded builtin")] is False
    assert flags[("document_deliverables", "builtin copy, not loaded")] is True and flags[("document_deliverables", "contrib copy, loaded")] is False


def test_a_missing_measured_list_loads_no_built_in_skill(world, monkeypatch):
    seed_builtins(world.home)
    point_measured_list(monkeypatch, world.home / "nope.json")
    assert "/automation" not in names_of(build_agy_command_groups_for(str(world.project), world.home))


def point_measured_list(monkeypatch, path) -> None:
    from src.core.agy import skill_roots
    monkeypatch.setattr(skill_roots, "BUILTIN_SKILLS_PATH", path)
    skill_roots._MEASURED_CACHE.clear()
    skill_roots._LOGGED.clear()


@pytest.mark.parametrize("body", ["[]", '{"loaded": null}', '{"loaded": 3}', '{"loaded": [1, 2]}', '{"loaded": [], "checksum": 5}', "not json", ""])
def test_a_malformed_measured_list_loads_nothing_and_breaks_no_skill_list(world, monkeypatch, tmp_path, body):
    from src.core.agy import skill_roots
    seed_builtins(world.home)
    bad = tmp_path / "list.json"
    bad.write_text(body, encoding="utf-8")
    point_measured_list(monkeypatch, bad)
    assert skill_roots._loaded_builtin_folders() == frozenset()
    assert isinstance(skill_roots._loaded_builtin_folders(), frozenset)
    assert "/run-workflow" not in names_of(build_agy_command_groups_for(str(world.project), world.home))
    assert world.client.get("/api/v1/sessions/ses_claude/skills").json()["state"] == "ok"
    assert world.client.get("/api/v1/sessions/ses_agy/skills").json()["state"] == "ok"
    bad.write_text('{"loaded": ["builtin/skills/run-workflow"]}', encoding="utf-8")
    assert skill_roots._loaded_builtin_folders() == frozenset({"builtin/skills/run-workflow"})


def test_a_list_measured_on_another_agy_build_is_used_but_says_not_measured(world, monkeypatch, tmp_path):
    from src.core.agy import skill_roots
    seed_builtins(world.home)
    base = world.home / ".gemini" / "antigravity-cli" / "builtin"
    (base / ".checksum").write_text("builtin:aaa\ncontrib:bbb\n", encoding="utf-8")
    listfile = tmp_path / "list.json"
    listfile.write_text('{"loaded": ["builtin/skills/run-workflow", "builtin/contrib/skills/document_deliverables"], "checksum": {"builtin": "aaa", "contrib": "bbb"}}', encoding="utf-8")
    point_measured_list(monkeypatch, listfile)
    inv = inventory_for(world.home, world.project)
    flags = {loc["name"]: (loc["not_loaded"], loc["not_measured"]) for g in inv["skills"] for loc in g["locations"] if loc["harness"] == "agy" and loc["scope"] == "system"}
    assert flags["generative_ui"] == (True, False)
    (base / ".checksum").write_text("builtin:zzz\ncontrib:bbb\n", encoding="utf-8")
    inv = inventory_for(world.home, world.project)
    flags = {loc["name"]: (loc["not_loaded"], loc["not_measured"]) for g in inv["skills"] for loc in g["locations"] if loc["harness"] == "agy" and loc["scope"] == "system"}
    assert flags["generative_ui"] == (True, True) and flags["run-workflow"] == (False, False)
    assert "/run-workflow" in names_of(build_agy_command_groups_for(str(world.project), world.home))


def test_the_census_and_tokens_ignore_an_unloaded_builtin_skill(world):
    from src.core.skill_manager.census import build_census
    seed_builtins(world.home)
    rows = {r["name"]: r for r in build_census(inventory_for(world.home, world.project), None)["skills"]}
    assert rows["generative_ui"]["tokens_est"] == 0 and rows["generative_ui"]["states"] == {}
    assert rows["run-workflow"]["tokens_est"] > 0 and rows["run-workflow"]["states"] == {"agy": "on"}


def test_a_codex_skill_keeps_its_scope_and_refusals_when_its_personal_folder_is_linked_into_the_open_project(tmp_path, monkeypatch):
    from src.core.skill_manager.remove import remove_location
    from src.core.skill_manager.types import OverrideError
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    (home / ".gemini" / "config").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "repo"
    (project / ".git").mkdir(parents=True)
    skill(project / ".agents" / "skills", "codex-skill")
    (home / ".agents").mkdir()
    (home / ".agents" / "skills").symlink_to(project / ".agents" / "skills", target_is_directory=True)
    inv = inventory_for(home, project)
    locs = [loc for g in inv["skills"] for loc in g["locations"] if loc["name"] == "codex-skill" and loc["harness"] == "codex"]
    assert len(locs) == 1 and locs[0]["scope"] == "personal"
    root = next(r for r in inv["roots"] if r["root_key"] == locs[0]["root_key"])
    assert root["is_symlink"] is True
    with pytest.raises(OverrideError):
        remove_location(locs[0], root, "20260101T000000Z")


def test_a_clean_agy_column_spelling_makes_the_merged_column_writable(world):
    p = world.project.parent / "twin"
    skill(p / "_agents" / "skills", "x")
    (p / ".git").mkdir(parents=True)
    (p / ".agent").symlink_to(p / "_agents", target_is_directory=True)
    from tests.helpers.catalog_app import register_projects
    register_projects(world.state, [p])
    body = world.client.get("/api/v1/skills/command-center").json()
    real = str((p / "_agents" / "skills").resolve())
    (column,) = [c for c in body["columns"] if c["path"] == real and c["harness"] == "agy"]
    assert column["writable"] is True and column["readonly_reason"] is None
