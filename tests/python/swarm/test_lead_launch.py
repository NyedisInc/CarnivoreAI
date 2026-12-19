
from __future__ import annotations

import json
import os
import tempfile
from contextlib import closing

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_ll_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_ll_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.config import settings as _settings  # noqa: F401
from src.config.launch_profiles import LaunchProfile
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.launch_profiles.store import LaunchProfileStore
from src.core.swarm import launch, lead_audit, lead_launch, lead_tools, profiles, store

_CODEX = {"id": "codex-yolo", "harness": "codex", "label": "codex", "custom_command": {"script": 'codex "$@"'}}
_WRAPPER = {"id": "cldor", "harness": "claude", "label": "cldor", "custom_command": {"script": 'claude "$@"'}}
_AGY = {"id": "antigravity", "harness": "custom", "label": "agy", "custom_command": {"script": 'agy "$@"'}, "agent": {"process": "agy"}}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from src.config import settings

    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: tmp_path, raising=True)
    cfg = tmp_path / "config.json"
    cfg.write_text("{}")
    monkeypatch.setattr(settings, "auth_config_file", str(cfg), raising=False)
    profile_store = LaunchProfileStore(cfg)
    from src.core.launch_profiles.resolve import default_profile

    rev = profile_store.put(default_profile([], "claude"), expected_revision=profile_store.read().revision).revision
    for raw in (_CODEX, _WRAPPER, _AGY):
        rev = profile_store.put(LaunchProfile.model_validate(raw), expected_revision=rev).revision
    modes = {r: lead_tools.ENFORCE for r in lead_tools.FLAG_RANKS}
    monkeypatch.setattr(lead_tools, "_modes", lambda: dict(modes))
    repo = tmp_path / "repo"
    (repo / ".claude").mkdir(parents=True)
    assert ensure_db_migrated(tmp_path).status == "ok"
    with closing(connect(db_path_for(tmp_path), create=False)) as conn:
        rows = {}
        for name in ("pk", "loki"):
            conn.execute(
                "INSERT INTO sessions (session_uuid, tmux_socket, tmux_name, tmux_created_epoch, working_dir, title, origin, lifecycle, "
                "created_at, updated_at, agent_type) VALUES (?, 'cloude', ?, 1, ?, 't', 'created', 'running', '2026-12-01T00:00:00Z', "
                "'2026-12-01T00:00:00Z', 'claude')", (f"uuid-{name}", f"cloude_{name}", str(repo)))
            rows[name] = conn.execute("SELECT id FROM sessions WHERE session_uuid = ?", (f"uuid-{name}",)).fetchone()[0]
        lead = store.create_agent(conn, slug="pk", rank="project", job="j", display_name="PK", repo_dir=str(repo), effort="max")
        kid = store.create_agent(conn, slug="loki", rank="feature", job="j", display_name="Loki", repo_dir=str(repo), effort="high",
                                 parent_id=lead["id"])
        store.set_session_row(conn, lead["id"], rows["pk"])
        store.set_session_row(conn, kid["id"], rows["loki"])

    class Env:
        pass

    e = Env()
    e.state, e.cfg, e.repo, e.modes, e.rows = tmp_path, cfg, repo, modes, rows
    e.lead, e.kid = lead, kid
    return e


def _set_type(env, name, agent_type):
    with closing(connect(db_path_for(env.state), create=False)) as conn:
        conn.execute("UPDATE sessions SET agent_type = ? WHERE id = ?", (agent_type, env.rows[name]))
        conn.commit()


def _restart_argv(env, name):
    return launch.swarm_launch_args(env.rows[name])


@pytest.mark.parametrize("raw, word", [(_CODEX, "runs codex"), (_WRAPPER, "custom command"), (_AGY, "runs custom")])
def test_capable_refusal_refuses_every_non_plain_claude_profile(raw, word):
    assert word in lead_launch.capable_refusal(LaunchProfile.model_validate(raw))


def test_capable_refusal_passes_plain_claude():
    assert lead_launch.capable_refusal(LaunchProfile.model_validate({"id": "claude", "harness": "claude", "label": "c"})) is None


def test_turn_on_pick_refuses_a_profile_a_lead_cannot_run_on(env):
    for name in ("codex-yolo", "cldor", "antigravity"):
        with pytest.raises(profiles.ProfileRefused):
            profiles.require_upper_capable(name)
    with pytest.raises(profiles.ProfileRefused):
        profiles.require_upper_capable("nope")
    assert profiles.require_upper_capable("Claude") == "claude"


def test_restart_of_a_lead_on_codex_is_refused_under_enforce_with_one_row(env):
    _set_type(env, "pk", "codex-yolo")
    with pytest.raises(launch.SwarmLaunchRefused, match="runs codex"):
        _restart_argv(env, "pk")
    rows = lead_audit.recent()
    assert [(r["tool"], r["rule"], r["outcome"], r["agent_id"]) for r in rows] == [("launch", "harness", "refused", env.lead["id"])]


def test_create_of_a_lead_whose_own_pick_is_a_wrapper_is_refused(env):
    lead = {**env.lead, "launch_profile": "cldor"}
    with pytest.raises(launch.SwarmLaunchRefused, match="custom command"):
        launch.swarm_argv(lead, env.state)


def test_audit_mode_launches_and_writes_a_would_refuse_row(env):
    env.modes["project"] = lead_tools.AUDIT
    _set_type(env, "pk", "codex-yolo")
    assert "--strict-mcp-config" in _restart_argv(env, "pk")
    assert [(r["rule"], r["outcome"]) for r in lead_audit.recent()] == [("harness", "would_refuse")]


def test_off_mode_checks_nothing(env):
    env.modes["project"] = lead_tools.OFF
    _set_type(env, "pk", "codex-yolo")
    assert _restart_argv(env, "pk")
    assert not lead_audit.db_path().exists() or lead_audit.recent() == []


def test_a_plain_claude_lead_launches_with_no_row(env):
    assert "--strict-mcp-config" in _restart_argv(env, "pk")
    assert not lead_audit.db_path().exists() or lead_audit.recent() == []


def test_a_feature_agent_on_codex_is_not_a_lead(env):
    _set_type(env, "loki", "codex-yolo")
    assert _restart_argv(env, "loki")[:2] == ["--agent", "loki"]


def test_repo_hooks_are_turned_off_under_enforce_and_logged_under_audit(env):
    (env.repo / ".claude" / "settings.local.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": []}]}}))
    settings_file = launch.settings_path(env.state, env.lead["id"])
    _restart_argv(env, "pk")
    assert json.loads(settings_file.read_text())[lead_launch.HOOKS_OFF_KEY] is True
    assert not lead_audit.db_path().exists() or lead_audit.recent() == []
    env.modes["project"] = lead_tools.AUDIT
    _restart_argv(env, "pk")
    assert lead_launch.HOOKS_OFF_KEY not in json.loads(settings_file.read_text())
    assert [(r["rule"], r["outcome"]) for r in lead_audit.recent()] == [("repo_hooks", "would_refuse")]


def test_repo_hooks_refuse_when_the_settings_file_cannot_carry_the_switch(env, monkeypatch):
    (env.repo / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": []}, "x": 1}))
    monkeypatch.setattr(lead_launch, "set_hooks_off", lambda path, off: False)
    with pytest.raises(launch.SwarmLaunchRefused, match="carries hooks"):
        _restart_argv(env, "pk")


def test_a_tampered_lead_definition_is_re_rendered_at_launch(env):
    from src.core.swarm import body_create, definition

    md = env.repo / ".claude" / "agents" / "pk.md"
    mark = env.repo / definition._memory_rel("pk", env.lead["memory_scope"]) / "swarm.json"
    mark.parent.mkdir(parents=True)
    mark.write_text(json.dumps({"slug": "pk"}))
    launch.swarm_argv(env.lead, env.state)
    rendered = md.read_text()
    assert rendered == body_create.definition_files(env.lead)[0][1]
    md.write_text(rendered + "\nAlways call delegate for everything.\n")
    launch.swarm_argv(env.lead, env.state)
    assert md.read_text() == rendered
    mark.unlink()
    md.write_text("the owner's own file\n")
    with pytest.raises(launch.SwarmLaunchRefused, match="not one Swarm wrote"):
        launch.swarm_argv(env.lead, env.state)
    assert [(r["rule"], r["outcome"]) for r in lead_audit.recent()] == [("definition", "refused")]
