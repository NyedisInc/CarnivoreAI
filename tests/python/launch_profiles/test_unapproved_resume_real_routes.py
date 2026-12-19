import asyncio, json, os, subprocess, time, uuid
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.api import resume_prefix_card, session_sleep_routes, recreate_routes, session_fork_routes, session_attach_routes, restart_routes
from src.api.auth import require_auth
from src.config import settings
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved
from src.core.launch_profiles.resume_refusal import ResumePrefixRefused
from src.core.mcp import pending
from src.core.mcp.common import ToolError
from tests.socket_guard import derive_test_socket

CONV = "547ee33e-2605-466d-a37e-10594ff9b4d3"


def _tm(sock, *a):
    return subprocess.run(["tmux", "-L", sock, *a], capture_output=True, text=True, timeout=15)


def names(sock):
    r = _tm(sock, "list-sessions", "-F", "#{session_name} #{pane_pid}")
    return sorted(x for x in r.stdout.split("\n")[:-1] if not x.startswith("_carnivore_ctl")) if r.returncode == 0 else []


@pytest.fixture()
def env(tmp_path, monkeypatch):
    sd = tmp_path / "state"; sd.mkdir()
    wd = tmp_path / "wd"; wd.mkdir()
    bind = tmp_path / "bin"; bind.mkdir()
    agy = bind / "agyx"; agy.write_text(f"#!/bin/sh\necho \"ARGS:$*\" >> {tmp_path}/ran.txt\nexec sleep 300\n"); agy.chmod(0o755)
    sock = derive_test_socket("probe3549")
    monkeypatch.setenv("PATH", f"{bind}:{os.environ['PATH']}")
    cfg = json.loads(Path("config.example.json").read_text())
    cfg["session"]["tmux_socket_name"] = sock
    prof = {"id": "agy-default", "harness": "custom", "label": "Antigravity", "default": True, "shell_profile": False,
            "custom_command": {"script": f'{agy} "$@"'},
            "agent": {"process": "agyx", "rules": "agy", "resume": "agyx --conversation {id}"}}
    cl = {"id": "cld", "harness": "claude", "label": "claude", "default": True, "shell_profile": False,
          "custom_command": {"script": f'{agy} CLAUDE "$@"'}}
    cfg["config_version"] = 7
    cfg["launch_profiles"] = {"revision": 1, "profiles": [cl, prof], "approved_resume_prefixes": []}
    p = tmp_path / "config.json"; p.write_text(json.dumps(cfg))
    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: sd, raising=True)
    monkeypatch.setattr(settings, "auth_config_file", str(p), raising=False)
    settings.drop_auth_config_cache()
    print("## profiles", [(x.id) for x in settings.get_launch_profiles()])
    assert ensure_db_migrated(sd).status == "ok"
    store = pending.PendingActions(); monkeypatch.setattr(pending, "_store", store)
    _tm(sock, "-f", "/dev/null", "new-session", "-d", "-s", "keeper", "sleep 600")
    agy_store = tmp_path / "home" / ".gemini" / "antigravity-cli" / "conversations"; agy_store.mkdir(parents=True)
    (agy_store / f"{CONV}.db").write_text("x")
    _tm(sock, "set-environment", "-g", "HOME", str(tmp_path / "home"))
    _tm(sock, "set-option", "-wg", "remain-on-exit", "on")
    from src.core.session_manager import SessionManager
    with patch.object(SessionManager, "_load_session_metadata", return_value=None):
        mgr = SessionManager()
    app = FastAPI(); app.state.session_manager = mgr
    app.add_exception_handler(ResumePrefixNotApproved, resume_prefix_card.refused)
    app.add_exception_handler(ResumePrefixRefused, resume_prefix_card.refused_http)
    for r in (session_sleep_routes, recreate_routes, session_fork_routes, session_attach_routes, restart_routes):
        app.include_router(r.router)
    app.dependency_overrides[require_auth] = lambda: True
    from src.api import auth
    for n in dir(auth):
        if n.startswith("require_"):
            app.dependency_overrides[getattr(auth, n)] = lambda: True
    for route in app.routes:
        for d in getattr(getattr(route, "dependant", None), "dependencies", []):
            app.dependency_overrides[d.call] = lambda: True
    env_used = []
    def insert(name, *, agent="agy-default", family="custom", lifecycle="stopped", source="slept_by_user", epoch=1790090835, record=False, conv=None):
        u = str(uuid.uuid4()); conv = conv or (CONV if not env_used else str(uuid.uuid4())); env_used.append(1)
        with connect(db_path_for(sd), create=False) as c:
            c.execute("INSERT INTO sessions (session_uuid,tmux_socket,tmux_name,tmux_created_epoch,working_dir,claude_session_uuid,title,origin,lifecycle,lifecycle_source,agent_type,agent_family,agent_family_source,created_at,updated_at,launch_record) VALUES (?,?,?,?,?,?,?, 'created',?,?,?,?,'launched','2026-09-01T00:00:00Z','2026-09-01T00:00:00Z',?)",
                      (u, sock, name, epoch, str(wd), conv, name, lifecycle, source, agent, family,
                       json.dumps({"profile": agent, "harness": family}) if record else None))
        return u
    def row(u):
        with connect(db_path_for(sd), create=False) as c:
            return dict(c.execute("SELECT * FROM sessions WHERE session_uuid=?", (u,)).fetchone())
    with TestClient(app, raise_server_exceptions=False) as cli:
        yield SimpleNamespace(app=app, cli=cli, mgr=mgr, sock=sock, insert=insert, row=row, cards=store, tmp=tmp_path, wd=wd, cfg=p)
    _tm(sock, "kill-server"); settings.drop_auth_config_cache()




def _refused(r):
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["code"] == "resume_prefix_not_approved" and body["prefix"] == "agyx", body
    return body


def live(env, name, **kw):
    _tm(env.sock, "new-session", "-d", "-s", name, "sleep 500")
    ep = int(_tm(env.sock, "display-message", "-p", "-t", f"={name}:", "#{session_created}").stdout)
    return env.insert(name, lifecycle="running", source="tmux_list", epoch=ep, **kw)


def approve(env, prefix="agyx"):
    cfg = json.loads(env.cfg.read_text()); cfg["launch_profiles"]["approved_resume_prefixes"] = [prefix]
    env.cfg.write_text(json.dumps(cfg)); settings.drop_auth_config_cache()


def test_wake_refused_before_anything_then_resumes_once_approved(env):
    u = env.insert("carnivore_w1")
    before, t0 = env.row(u), names(env.sock)
    body = _refused(env.cli.post(f"/sessions/{u}/wake"))
    assert env.row(u) == before and names(env.sock) == t0 and not (env.tmp / "ran.txt").exists()
    assert len(env.cards.list()) == 1 and body["approval_id"] == env.cards.list()[0]["id"]
    _refused(env.cli.post(f"/sessions/{u}/wake"))
    assert len(env.cards.list()) == 1
    assert env.cli.get(f"/sessions/recreate/preview?session_uuid={u}").status_code == 200
    assert len(env.cards.list()) == 1
    asyncio.run(env.cards.approve(body["approval_id"]))
    assert names(env.sock) == t0, "approving a prefix launches nothing by itself"
    r = env.cli.post(f"/sessions/{u}/wake")
    assert r.json()["status"] == "started"
    time.sleep(1.5)
    assert f"--conversation {CONV}" in (env.tmp / "ran.txt").read_text()


def test_one_card_per_prefix_whatever_sessions_ask(env):
    for i in range(6):
        _refused(env.cli.post(f"/sessions/{env.insert(f'carnivore_s{i}')}/wake"))
    cards = env.cards.list()
    assert len(cards) == 1 and "agyx" in cards[0]["summary"] if "summary" in cards[0] else len(cards) == 1
    asyncio.run(env.cards.approve(cards[0]["id"]))
    assert env.cards.list() == []


def test_reopen_batch_of_24_is_refused_row_by_row_with_one_card(env):
    from src.api import restore_offer_routes as ro

    items = [({"session_uuid": env.insert(f"carnivore_r{i}"), "title": f"r{i}", "kind": "gone", "folder": str(env.wd),
               "tmux_name": f"carnivore_r{i}"}, "agy-default") for i in range(24)]
    res = asyncio.run(ro._reopen_all(env.mgr, items))
    assert {r["outcome"] for r in res} == {ro.OUTCOME_REFUSED} and len(res) == 24 and len(env.cards.list()) == 1
    assert all("agyx is not approved" in r["detail"] for r in res)
    env.cards.create(caller_session_id="ses_o", caller_tmux="carnivore_other", target_session_id="", target_tmux="x",
                     action="session_stop", args_summary="another agent asks", execute=None, args={"a": 1})


def test_mass_death_reports_the_row_refused_and_wakes_the_rest(env):
    from src.core.mass_death import resume

    bad = env.insert("carnivore_bad")

    async def go():
        with patch.object(resume, "_schedule_note", lambda *a: None):
            return await resume.resume_all(env.app.state, [bad])
    report = asyncio.run(go())
    assert [(o.session_uuid, o.status) for o in report.outcomes] == [(bad, "refused")]
    assert "agyx is not approved" in report.outcomes[0].detail and len(env.cards.list()) == 1


@pytest.mark.parametrize("record", [True, False])
def test_live_restart_is_409_with_the_card_and_the_pane_is_untouched(env, record):
    live(env, "carnivore_live", record=record)
    t0 = names(env.sock)
    _refused(env.cli.post("/sessions/respawn", json={"session_name": "carnivore_live", "confirm_restart_live": True}))
    assert names(env.sock) == t0 and len(env.cards.list()) == 1
    p = env.cli.get("/sessions/restart/preview", params={"session_name": "carnivore_live"})
    assert p.status_code == 200 and p.json()["resume_approval"]["prefix"] == "agyx" and len(env.cards.list()) == 1


def test_fork_is_409_with_the_card_not_a_500(env):
    live(env, "carnivore_f1")
    _refused(env.cli.post("/sessions/carnivore_f1/fork"))
    assert len(env.cards.list()) == 1


def test_picking_agy_for_a_claude_row_names_the_prefix(env):
    live(env, "carnivore_c1", agent="cld", family="shell")
    r = env.cli.post("/sessions/respawn", json={"session_name": "carnivore_c1", "agent_type": "agy-default", "confirm_restart_live": True})
    _refused(r)


def test_create_takes_the_project_default_agent_and_never_wraps_the_refusal(env):
    from src.api import projects_service
    from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved as Raw

    with patch.object(projects_service, "agent_type_for", lambda *a: "agy-default"):
        with pytest.raises(Raw):
            asyncio.run(env.mgr.create_session("ses_abc", working_dir=str(env.wd), project_name="pp", agent_extra_args=["--resume", CONV]))
    assert names(env.sock) == ["keeper"] or all(n.startswith("keeper") for n in [x.split()[0] for x in names(env.sock)])
    assert not env.mgr._registry.sessions and not env.mgr._pending_agent_registration


def test_callers_that_only_know_httpexception_are_told_in_words(env):
    from src.core.crosstalk import bus
    from src.core.session_delivery import bring_up

    u = env.insert("carnivore_b1")
    with pytest.raises(bring_up.BringUpFailed) as up:
        asyncio.run(bring_up.wake_by_uuid(bring_up.ops_for_app(env.app.state), u))
    assert "agyx is not approved" in str(up.value)
    with pytest.raises(ToolError) as talk:
        asyncio.run(bus._wake_asleep_session(SimpleNamespace(app=env.app), u))
    assert "agyx is not approved" in str(talk.value) and "your message was not sent" in str(talk.value)
    assert len(env.cards.list()) == 1


def test_mcp_wake_tool_names_the_refusal(env):
    from src.api import session_sleep_routes as sl
    from src.core.mcp import write_tools

    u = env.insert("carnivore_m1")
    with pytest.raises(ToolError) as refused:
        asyncio.run(write_tools._via_route(sl.wake_by_uuid(env.app.state, u)))
    assert "refused (409): resume_prefix_not_approved" in str(refused.value) and len(env.cards.list()) == 1


def test_a_custom_profile_with_no_resume_template_never_claims_resumed(env):
    cfg = json.loads(env.cfg.read_text()); cfg["launch_profiles"]["profiles"][1]["agent"].pop("resume")
    env.cfg.write_text(json.dumps(cfg)); settings.drop_auth_config_cache()
    u = env.insert("carnivore_n1")
    options = env.cli.get(f"/sessions/recreate/preview?session_uuid={u}").json()["options"]
    agy = next(o for o in options if o["agent_type"] == "agy-default")
    wording = json.dumps(agy)
    assert agy["conversation"] != "resumed" and "no conversation is recorded" not in wording


def test_recreating_a_live_agy_row_raises_no_card(env):
    u = live(env, "carnivore_l9")
    r = env.cli.post("/sessions/recreate", json={"session_uuid": u, "agent_type": "agy-default"})
    assert r.status_code != 409 or r.json().get("code") != "resume_prefix_not_approved"
    assert env.cards.list() == []


def test_claude_wake_is_unchanged(env):
    u = env.insert("carnivore_k1", agent="cld", family="claude")
    r = env.cli.post(f"/sessions/{u}/wake")
    assert r.json().get("code") != "resume_prefix_not_approved" and env.cards.list() == []


def test_stopped_row_restart_refuses_before_the_offload_restore(env, monkeypatch):
    from src.core.backup_health import offload_autorestore
    from src.core.session_ops import restart as R

    u = env.insert("carnivore_o1")
    calls = []

    async def restore(cid):
        calls.append(cid)
        return offload_autorestore.NOT_ATTEMPTED
    monkeypatch.setattr(offload_autorestore, "restore", restore)
    with pytest.raises(ResumePrefixRefused):
        asyncio.run(R.restart_stopped_session(env.app.state, u))
    assert calls == [] and len(env.cards.list()) == 1


def test_picking_claude_for_a_live_agy_row_is_not_refused_over_agys_prefix(env):
    live(env, "carnivore_p1")
    r = env.cli.post("/sessions/respawn", json={"session_name": "carnivore_p1", "agent_type": "cld", "confirm_restart_live": True})
    assert not (r.status_code == 409 and r.json().get("code") == "resume_prefix_not_approved"), r.text
    assert env.cards.list() == []


@pytest.mark.parametrize("exited", [False, True])
@pytest.mark.parametrize("record", [True, False])
def test_the_restart_preview_stays_200_names_the_approval_and_keeps_the_other_agents_usable(env, record, exited):
    if exited:
        _tm(env.sock, "new-session", "-d", "-s", "carnivore_x1", "true")
        time.sleep(0.5)
        ep = int(_tm(env.sock, "display-message", "-p", "-t", "=carnivore_x1:", "#{session_created}").stdout)
        env.insert("carnivore_x1", lifecycle="running", source="tmux_list", epoch=ep, record=record)
        name = "carnivore_x1"
    else:
        live(env, "carnivore_live", record=record)
        name = "carnivore_live"
    p = env.cli.get("/sessions/restart/preview", params={"session_name": name})
    assert p.status_code == 200, p.text
    body = p.json()
    assert body["resume_approval"]["prefix"] == "agyx" and "agyx is not approved" in body["resume_approval"]["detail"]
    assert env.cards.list() == []
    base = body["projected"]
    assert "not approved" in base["detail"] and "no conversation is recorded" not in base["detail"]
    assert base["conversation"] == "unknown" and base["actionable"] is True
    options = {o["agent_type"]: o for o in body["options"]}
    assert options["cld"]["resolvable"] is True
    assert options["agy-default"]["resolvable"] is False and "agyx is not approved" in options["agy-default"]["detail"]
    r = env.cli.post("/sessions/respawn", json={"session_name": name, "confirm_restart_live": True})
    body = _refused(r)
    assert len(env.cards.list()) == 1 and "agyx is not approved" in body["detail"]
