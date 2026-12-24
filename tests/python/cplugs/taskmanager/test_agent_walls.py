
from __future__ import annotations

import asyncio
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.core.approvals import dialog_gate
from src.core.approvals.extract import extract_dialog
from src.core.approvals.startup_extract import decode_startup_choice
from src.core.db import connect, db_path_for
from src.core.mcp import key_gate, pending, write_tools
from src.core.mcp.caller import AgentCaller
from src.core.mcp.common import ToolError
from src.core.pack.span import proxy_server
from src.core.session_delivery import input_lock
from src.core.session_status import STATUS_IDLE
from src.core.swarm import body, delivery
from src.plugins.host import session_actions
from src.plugins.taskmanager import held, mcp_artifact, schedule
from src.plugins.taskmanager.roles import service as roles_service
from tests.helpers.one_shot_fakes import CREATED_ID, FakeInfo, _client as paste_client, _session as fake_session
from tests.python.cplugs.taskmanager.conftest import no_held_tells_between_tests, plain_sessions_record_no_swarm_row  # noqa: F401
from tests.python.cplugs.taskmanager.paste_fakes import patch_paste
from tests.python.cplugs.taskmanager.test_task_manager_routes import app, client, note, row  # noqa: F401
from tests.python.cplugs.taskmanager.test_task_manager_schedule import ITEMS, arm, call, env, iso  # noqa: F401
from tests.python.mcp.test_beast_full_control import _call, world  # noqa: F401
from tests.python.session_delivery.test_gate_to_paste_wiring import GatedPane, _fast, _info, _send, _wrappers  # noqa: F401
from tests.python.swarm.test_swarm_body_queue import env as swarm_env  # noqa: F401

SCREENS = Path(__file__).resolve().parents[3] / "fixtures"
PERMISSION = (SCREENS / "approvals" / "claude_permission.txt").read_text()
TRUST = (SCREENS / "startup_screens" / "trust_dialog.txt").read_text()
QUIET = "⏺ done\n\n────────\n❯ \n────────\n  ? for shortcuts"


@pytest.fixture()
def pane(world, monkeypatch):  # noqa: F811
    screen, sent = {"text": QUIET}, []

    async def verdict(app_state, session_id, capture=None):
        return dialog_gate.CLEAR if screen["text"] == QUIET else dialog_gate.OPEN

    async def decoded(app, info):
        return extract_dialog(screen["text"], "claude")

    async def do_send(app, target_id, epoch, data, seen=None):
        sent.append((target_id, data))
        return {"ok": True}

    monkeypatch.setattr(dialog_gate, "dialog_verdict", verdict)
    monkeypatch.setattr(key_gate, "_decoded", decoded)
    async def no_held_message(app, info):
        return False

    monkeypatch.setattr(write_tools, "_do_send_keys", do_send)
    monkeypatch.setattr(write_tools, "gate_enabled", lambda: False)
    monkeypatch.setattr(write_tools.held_peer_gate, "shows_held_peer_message", no_held_message)
    return screen, sent, world[1]


@pytest.mark.parametrize("target", ["cloude_b", "cloude_a"], ids=["another session", "its own"])
def test_keys_at_a_dialog_wait_for_the_owner_with_the_cross_session_hold_off(pane, target) -> None:
    screen, sent, _ = pane
    screen["text"] = PERMISSION
    assert "pending" in str(_call("session_send_keys", {"target": target, "keys": ["Enter"]})) and sent == []
    assert [i["action"] for i in pending.get_store().list()] == ["session_send_keys"]


def test_keys_at_a_pane_that_asks_nothing_still_run_without_a_card(pane) -> None:
    _, sent, _armed = pane
    assert "pending" not in str(_call("session_send_keys", {"target": "cloude_b", "text": "hi", "keys": ["Enter"]}))
    assert len(sent) == 1 and pending.get_store().list() == []


@pytest.mark.parametrize("target, text, keys, runs", [
    ("cloude_b", PERMISSION, ["Enter"], True),
    ("cloude_b", PERMISSION, ["Down", "Enter"], False),
    ("cloude_b", TRUST, ["Enter"], False),
    ("cloude_a", PERMISSION, ["Enter"], False),
], ids=["plain yes", "a moved cursor", "a startup screen", "its own dialog"])
def test_beast_mode_covers_only_what_an_answer_would(pane, target, text, keys, runs) -> None:
    screen, sent, armed = pane
    screen["text"], armed["on"] = text, True
    _call("session_send_keys", {"target": target, "keys": keys})
    assert bool(sent) is runs


def test_a_dialog_that_opens_before_the_write_stops_the_keys(monkeypatch) -> None:
    info = SimpleNamespace(tmux_session="t", session_row_id=1, activity_status=STATUS_IDLE, startup_gate="ready",
                           session=SimpleNamespace(id="ses_t"))

    async def look(app, seen_info, data=b""):
        return key_gate.Pane(open=True, fingerprint="f")

    async def resolved(app, target_id, epoch):
        return info

    def admit(*args, **kwargs):
        raise AssertionError("keys reached the pane")

    monkeypatch.setattr(key_gate, "look", look)
    monkeypatch.setattr(write_tools, "_resolved_again", resolved)
    monkeypatch.setattr(write_tools, "hold_check", lambda *args: SimpleNamespace(held=False))
    monkeypatch.setattr(write_tools.swarm_delivery, "record_for_session_row", lambda *args: None)
    monkeypatch.setattr(input_lock, "admit", admit)
    with pytest.raises(ToolError, match="nothing was sent"):
        asyncio.run(write_tools._do_send_keys(None, "ses_t", 1, b"\r"))


def test_a_startup_screen_printed_above_the_composer_is_not_a_startup_screen() -> None:
    real, fake = TRUST.rstrip(), TRUST.rstrip() + "\n\n" + QUIET
    assert decode_startup_choice(real.splitlines()) is not None
    assert decode_startup_choice(fake.splitlines()) is None
    decoded = extract_dialog(fake, "claude")
    assert decoded is None or decoded.startup_kind is None


def test_every_paste_reads_the_screen_inside_the_pane_lock(monkeypatch) -> None:
    async def verdict(app_state, session_id, capture=None):
        return dialog_gate.OPEN

    monkeypatch.setattr(dialog_gate, "dialog_verdict", verdict)
    target = GatedPane()
    assert _send(target, _info("claude", "claude", "launch")) is not None and target.submitted == [] and target.enters == 0


def _verdict(screen: str, family: str = "claude") -> str:
    info = SimpleNamespace(activity_status=STATUS_IDLE, agent_family=family, agent_type=family, startup_gate="ready",
                           tmux_session="t", session=SimpleNamespace(id="s", agent_type=family))

    async def get(session_id):
        return info

    async def capture(name):
        return screen

    state = SimpleNamespace(session_manager=SimpleNamespace(get_session_info=get))
    return asyncio.run(dialog_gate.dialog_verdict(state, "s", capture=capture))


def test_a_reply_that_quotes_a_startup_question_above_the_input_box_holds_nothing() -> None:
    quoted = "⏺ it says: Yes, I trust this folder\n  Enter to confirm · Esc to cancel\n\n"
    assert _verdict(quoted + QUIET) == dialog_gate.CLEAR
    assert _verdict(quoted + QUIET.replace("❯ ", "! git status")) == dialog_gate.CLEAR
    assert _verdict(TRUST) == dialog_gate.OPEN
    assert _verdict("  ────────────\n  ❯ \n  ────────────\n" + TRUST) == dialog_gate.OPEN


def test_claudes_words_in_a_codex_pane_hold_nothing_and_codex_screens_still_do() -> None:
    quoted = "  Yes, I trust this folder\n  Enter to confirm · Esc to cancel\n\n› Summarize recent commits\n\n  92% context left\n"
    assert _verdict(quoted, "codex") == dialog_gate.CLEAR
    assert _verdict("  Do you trust the contents of this directory?\n\n› 1. Yes, continue\n  2. No, quit\n", "codex") == dialog_gate.OPEN
    for name in ("startup_screens/codex_update_prompt.txt", "approvals/codex_command.txt"):
        assert _verdict((SCREENS / name).read_text(), "codex") == dialog_gate.OPEN
    assert _verdict(TRUST, "codex") == dialog_gate.OPEN


def test_one_failed_pane_read_holds_a_task_manager_tell_instead_of_dropping_it(client, app, monkeypatch) -> None:  # noqa: F811
    async def unread(request, session_id, text):
        raise HTTPException(status_code=409, detail={"code": "dialog_unreadable", "message": "the pane could not be read"})

    patch_paste(monkeypatch, unread)
    client.post("/api/v1/cplugs/huddle/lists/12/items", json={"text": "x"})
    note(app, "ses_old", "12", 100.0)
    result = client.post("/api/v1/cplugs/huddle/send", json={"lists": ["12"]}).json()["results"][0]
    held.reset()
    assert (result["status"], result["code"]) == ("held", "dialog_unreadable")


def test_one_failed_pane_read_never_loses_the_wake_prompt_or_leaves_a_delivery_row(swarm_env, monkeypatch) -> None:  # noqa: F811
    reads: list[str] = []

    async def capture(manager, tmux_name):
        reads.append(tmux_name)
        return None if len(reads) == 1 else "> \n"

    info = FakeInfo(STATUS_IDLE, "ready", "claude", "claude")
    info.session = fake_session(CREATED_ID, agent_type="claude")
    info.session.tmux_created_epoch = 1
    client, backend = paste_client(agent_type="claude", info=info)

    async def live_info(app_state, agent):
        return info

    monkeypatch.setattr(dialog_gate, "_default_capture", capture)
    monkeypatch.setattr(body, "live_info", live_info)
    monkeypatch.setattr(delivery, "RETRY_S", 0.01)
    for name in ("_queues", "_pending", "_drainers", "_locks"):
        monkeypatch.setattr(delivery, name, {})
    database = db_path_for(swarm_env.state_dir)
    with closing(connect(database, create=False)) as conn:
        conn.execute("UPDATE swarm_agents SET state='awake' WHERE id=?", (swarm_env.agent_id,))
        conn.commit()

    async def go() -> str:
        first = await delivery.deliver_text(client.app.state, swarm_env.agent_id, "the orders", source="wake_prompt",
                                            authority="data", source_ref="wake:1")
        for _ in range(200):
            if not delivery._pending.get(swarm_env.agent_id):
                break
            await asyncio.sleep(0.01)
        return first

    assert asyncio.run(go()) == "held"
    with closing(connect(database, create=False)) as conn:
        rows = conn.execute("SELECT source_ref FROM swarm_deliveries").fetchall()
    assert backend.pastes == ["the orders"] and [r[0] for r in rows] == ["wake:1"]


@pytest.mark.parametrize("name", ["startup_screens/held-always-44x44.txt", "startup_screens/held-clipped-44x9.txt",
                                  "approvals/multiq/26-review-all-answered.txt"])
def test_the_held_message_confirm_and_the_question_review_are_the_owners(name) -> None:
    assert _verdict((SCREENS / name).read_text()) == dialog_gate.OPEN


def test_interrupt_never_presses_escape_into_a_dialog(pane, monkeypatch) -> None:
    from src.api import session_interrupt_routes

    screen, _, _armed = pane
    screen["text"], seen = PERMISSION, []

    async def interrupt(request, session_id, body):
        seen.append(session_id)

    monkeypatch.setattr(session_interrupt_routes, "interrupt_session", interrupt)
    assert "pending" in str(_call("session_interrupt", {"target": "cloude_a"})) and seen == []


def _no_session(env, monkeypatch) -> None:  # noqa: F811
    env.set_rows([])

    async def asleep(request):
        return []

    async def start(request, project_id):
        env.started.append(project_id)
        env.set_rows([row("ses_fresh", 12)])
        return "ses_fresh"

    monkeypatch.setattr(session_actions, "asleep", asleep)
    monkeypatch.setattr(session_actions, "start", start)
    monkeypatch.setattr(pending, "_store", pending.PendingActions())


def test_an_agents_schedule_starts_a_session_only_after_the_owner_approves(client, env, monkeypatch) -> None:  # noqa: F811
    _no_session(env, monkeypatch)
    item = env.add(client)
    assert call(env.app, "task_manager_update", {"item": item["id"], "fire_at": iso(3600)})[0]
    env.overdue(item["id"])

    async def scenario() -> None:
        await schedule.Scheduler(env.ctx).fire_due()
        assert env.started == [] and env.pasted == []
        cards = pending.get_store().list()
        assert [c["action"] for c in cards] == ["session_create"]
        assert "waits for your approval" in env.trigger(item["id"])["last_error"]
        await pending.get_store().approve(cards[0]["id"])

    asyncio.run(scenario())
    assert env.started == [12] and "by the agent cloude_a, not by the owner" in env.pasted[0][1]
    assert env.trigger(item["id"])["last_error"] is None


def test_an_agents_fire_now_on_a_new_item_cannot_start_a_session(client, env, monkeypatch) -> None:  # noqa: F811
    _no_session(env, monkeypatch)
    item = env.add(client)
    monkeypatch.setattr(schedule, "_scheduler", schedule.Scheduler(env.ctx))
    assert call(env.app, "task_manager_update", {"item": item["id"], "fire_now": True})[0]
    assert env.started == [] and [c["action"] for c in pending.get_store().list()] == ["session_create"]


def test_an_agents_schedule_still_wakes_a_sleeper_and_says_who_wrote_it(client, env, monkeypatch) -> None:  # noqa: F811
    _no_session(env, monkeypatch)
    item = env.add(client)

    async def asleep(request):
        return [] if env.woke else [{"session_uuid": "u-1", "project_id": 12, "last_activity": 1, "agent_type": "claude"}]

    async def wake(request, session_uuid):
        env.woke.append(session_uuid)
        env.set_rows([row("ses_woken", 12)])
        env.app.state.session_manager.durable = {"ses_woken": "u-1"}
        return {"status": "started"}

    async def keys(ctx_self, infos=None):
        return {"ses_woken": "u-1"}

    monkeypatch.setattr(session_actions, "asleep", asleep)
    monkeypatch.setattr(session_actions, "wake", wake)
    monkeypatch.setattr(type(env.ctx.sessions), "durable_keys", keys)
    assert call(env.app, "task_manager_update", {"item": item["id"], "fire_at": iso(3600)})[0]
    env.overdue(item["id"])
    asyncio.run(schedule.Scheduler(env.ctx).fire_due())
    assert env.woke == ["u-1"] and env.started == [] and pending.get_store().list() == []
    assert "by the agent cloude_a" in env.pasted[0][1]


@pytest.mark.parametrize("who", ["swarm agent", "beast mode", "owner re-armed it"])
def test_a_schedule_the_owner_beast_mode_or_a_swarm_agent_stands_behind_still_starts(client, env, monkeypatch, who) -> None:  # noqa: F811
    _no_session(env, monkeypatch)
    if who == "swarm agent":
        async def swarm(ctx, session_id):
            return True

        monkeypatch.setattr(roles_service, "is_swarm_body", swarm)
    if who == "beast mode":
        from src.core.mcp import beast_mode

        monkeypatch.setattr(beast_mode, "approval_skip", lambda action, own_dialog=False: True)
    item = env.add(client)
    assert call(env.app, "task_manager_update", {"item": item["id"], "fire_at": iso(3600)})[0]
    if who == "owner re-armed it":
        assert client.patch(f"{ITEMS}/{item['id']}", json={"fire_at": iso(7200)}).status_code == 200
    env.overdue(item["id"])
    asyncio.run(schedule.Scheduler(env.ctx).fire_due())
    assert env.started == [12] and pending.get_store().list() == []
    assert ("not by the owner" in env.pasted[0][1]) is (who == "beast mode")


@pytest.mark.parametrize("tool, args", [
    ("task_manager_reply", {"item": 1, "file_paths": ["/etc/hosts"]}),
    ("task_manager_batch_run", {"list_id": "12", "ops": [{"op": "reply", "file_paths": ["/etc/hosts"]}]}),
    ("task_manager_board_create", {"views": [{"file_path": "/etc/hosts"}]}),
])
def test_a_paired_computer_can_never_name_a_file_on_this_one(tool, args) -> None:
    body = proxy_server.ProxyCall(tool=tool, args=args, body_session_uuid="u" * 8, project_uid="p" * 8, home_agent_id=1)
    with pytest.raises(HTTPException) as seen:
        asyncio.run(proxy_server.run(None, "peer", body))
    assert seen.value.status_code == 409 and "inline" in seen.value.detail["code"]


def test_a_token_never_names_a_page_file_even_after_approval() -> None:
    approved = AgentCaller("mcp-token:1", "mcp-token:1", "mcp-token:1")
    with pytest.raises(ToolError, match="only a session running here"):
        asyncio.run(mcp_artifact.artifact(None, approved, {"item": 1, "title": "t", "file_path": "/tmp/x.html"},
                                          run=None, caller_key=None, touched=None, item_id=1))


def test_an_agents_title_on_the_owners_schedule_neither_holds_it_nor_types_its_words(client, env, monkeypatch) -> None:  # noqa: F811
    _no_session(env, monkeypatch)
    item = env.add(client)
    assert client.patch(f"{ITEMS}/{item['id']}", json={"fire_at": iso(3600)}).status_code == 200
    assert call(env.app, "task_manager_update", {"item": item["id"], "title": "drop the tables", "review_summary": "looked"})[0]
    env.overdue(item["id"])
    asyncio.run(schedule.Scheduler(env.ctx).fire_due())
    assert env.started == [12] and pending.get_store().list() == []
    assert "check the build" in env.pasted[0][1] and "drop the tables" not in env.pasted[0][1].split('. ')[0]
