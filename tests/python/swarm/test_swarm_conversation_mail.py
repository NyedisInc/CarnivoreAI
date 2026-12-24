
from __future__ import annotations

import base64
import json
import os
import secrets
import tempfile
from contextlib import closing
from types import SimpleNamespace

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_sm_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_sm_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.core.crosstalk import directory, store as xstore
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.mcp import swarm_tools, tools
from src.core.mcp.caller import AgentCaller
from src.core.swarm import store, stream
from src.models import Session, SessionInfo

KEY = "ghp_" + secrets.token_hex(18)
NAMES = ("lead", "worker", "stranger")
READER = AgentCaller("mcp-token:7", "mcp-token:7", "mcp-token:7", token_name="reader", scope="read")


def _who(key, name):
    return {"key": key, "id": f"ses_{name}", "uuid": key, "epoch": 100, "name": name, "provider": "claude", "model": None}


def _pane(name):
    return AgentCaller(f"ses_{name}", f"cloude_{name}", f"ses_{name}")


def _send(sender, receiver, text):
    a, b = (_who(f"uuid-{w}", w) if isinstance(w, str) else w for w in (sender, receiver))
    xstore.grant_contact(a["key"], b["key"], 100, 100)
    return f"xt:{xstore.reserve(sender=a, receiver=b, text=text, expect_reply=False)['id']}"


@pytest.fixture()
def world(tmp_path, monkeypatch):
    from src.config import settings

    monkeypatch.setattr(type(settings), "get_state_dir", lambda self: tmp_path, raising=True)
    assert ensure_db_migrated(tmp_path).status == "ok"
    ids, infos = {}, []
    with closing(connect(db_path_for(tmp_path), create=False)) as conn:
        for name in NAMES:
            conn.execute(
                "INSERT INTO sessions (session_uuid, tmux_socket, tmux_name, tmux_created_epoch, working_dir, title, origin, "
                "lifecycle, created_at, updated_at) VALUES (?, 'cloude', ?, 100, '/tmp/pk', 't', 'created', 'running', "
                "'2026-03-01T00:00:00Z', '2026-03-01T00:00:00Z')", (f"uuid-{name}", f"cloude_{name}"))
            row_id = conn.execute("SELECT id FROM sessions WHERE session_uuid = ?", (f"uuid-{name}",)).fetchone()[0]
            ids[name] = store.create_agent(conn, slug=name, rank="alpha" if name == "lead" else "feature", job=f"{name} job",
                                           display_name=name.title(), repo_dir=f"/tmp/pk-{name}", effort="high",
                                           parent_id=ids.get("lead"))["id"]
            store.set_session_row(conn, ids[name], row_id)
            infos.append(SessionInfo(session=Session(id=f"ses_{name}", working_dir="/tmp/pk", tmux_created_epoch=100),
                                     tmux_session=f"cloude_{name}", label=name, session_row_id=row_id, agent_family="claude"))
        question = conn.execute("INSERT INTO swarm_questions (text, state, answer_text, answered_by, created_at, answered_at) VALUES "
                                "(?, 'answered', 'the blue flag', ?, '2026-03-02T00:00:00Z', '2026-03-02T00:01:00Z')",
                                (f"which flag, {KEY}?", f"agent:{ids['lead']}")).lastrowid
        conn.execute("INSERT INTO swarm_question_askers (question_id, agent_id, asked_at) VALUES (?, ?, '2026-03-02T00:00:00Z')",
                     (question, ids["worker"]))

    async def read_thread(key, limit, cards=True):
        return [{"kind": "owner", "id": "msg:1", "at": 5.0, "text": f"use {KEY} for the push"},
                {"kind": "agent", "id": "msg:2", "at": 6.0, "text": "pushed"}]

    monkeypatch.setattr(stream.thread_port, "get", lambda: SimpleNamespace(read_thread=read_thread))
    order, report = _send("lead", "worker", f"order: deploy with {KEY}"), _send("worker", "lead", "report: deployed")
    gossip = _send("worker", "stranger", f"gossip: the key is {KEY}")

    async def list_session_infos():
        return infos

    return SimpleNamespace(ids=ids, infos=infos, manager=SimpleNamespace(list_session_infos=list_session_infos), order=order,
                           report=report, gossip=gossip, asked=f"q:{question}:ask:{ids['worker']}", answer=f"q:{question}:answer")


async def _ask(world, caller, name, **args):
    result = await tools.call_tool(world.manager, caller, "swarm_conversation", {"agent_id": world.ids[name], "limit": 200, **args})
    assert not result.get("isError"), result
    text = json.dumps(result)
    assert KEY not in text and KEY[4:] not in text
    return json.loads(result["content"][0]["text"])


def _ids(answer):
    return {e["id"] for e in answer["entries"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["read", "write"])
async def test_a_token_gets_no_message_between_agents_and_a_starred_owner_line(world, scope):
    answer = await _ask(world, AgentCaller("mcp-token:7", "mcp-token:7", "mcp-token:7", token_name="reader", scope=scope), "worker")
    text = json.dumps(answer)
    for words in ("order:", "report:", "gossip:", "which flag", "blue flag"):
        assert words not in text
    assert not _ids(answer) & {world.order, world.report, world.gossip, world.asked, world.answer}
    assert answer["messages_left_out"] == 5 and answer["left_out_why"] == swarm_tools.NOT_YOURS
    owner = next(e for e in answer["entries"] if e["id"] == "msg:1")
    assert owner["text"].startswith("use ") and owner["text"].endswith(" for the push") and "*" in owner["text"]


@pytest.mark.asyncio
async def test_a_token_reads_the_messages_it_sent_itself(world):
    mine = _send({**_who("mcp-token:7", "reader"), "id": "mcp-token:7", "uuid": None}, "worker", "hello from outside")
    answer = await _ask(world, READER, "worker")
    assert [e["text"] for e in answer["entries"] if e["kind"] == "traffic"] == ["hello from outside"] and mine in _ids(answer)
    assert answer["messages_left_out"] == 5


@pytest.mark.asyncio
async def test_an_agent_reads_its_own_conversation_in_full(world):
    answer = await _ask(world, _pane("worker"), "worker")
    assert {world.order, world.report, world.gossip, world.asked, world.answer, "msg:1", "msg:2"} <= _ids(answer)
    assert "messages_left_out" not in answer and "left_out_why" not in answer


@pytest.mark.asyncio
async def test_a_lead_reads_what_its_worker_sent_it_and_not_what_the_worker_sent_others(world):
    answer = await _ask(world, _pane("lead"), "worker")
    assert {world.order, world.report, world.asked, world.answer, "msg:1", "msg:2"} <= _ids(answer)
    assert world.gossip not in _ids(answer) and "gossip" not in json.dumps(answer)
    assert answer["messages_left_out"] == 1 and answer["left_out_why"] == swarm_tools.NOT_YOURS


@pytest.mark.asyncio
async def test_another_agent_sees_only_its_own_exchange(world):
    answer = await _ask(world, _pane("stranger"), "worker")
    assert world.gossip in _ids(answer) and "msg:1" in _ids(answer)
    assert not _ids(answer) & {world.order, world.report, world.asked, world.answer} and answer["messages_left_out"] == 4


@pytest.mark.asyncio
async def test_a_body_on_a_paired_computer_is_known_by_the_agent_it_was_bound_to(world):
    remote = AgentCaller("remote:peer-a:x", "cloude_lead", "remote:peer-a:x", proxied_agent_id=world.ids["worker"])
    assert "messages_left_out" not in await _ask(world, remote, "worker")
    answer = await _ask(world, remote, "lead")
    assert {world.order, world.report, world.answer} <= _ids(answer)
    answer = await _ask(world, remote, "stranger")
    assert world.gossip in _ids(answer) and "messages_left_out" not in answer


@pytest.mark.asyncio
async def test_a_caller_that_cannot_be_matched_gets_no_message_and_is_told_so(world, monkeypatch):
    world.infos[:] = [i for i in world.infos if i.tmux_session != "cloude_worker"]
    answer = await _ask(world, _pane("worker"), "worker")
    assert _ids(answer) >= {"msg:1", "msg:2"} and not any(e["kind"] == "traffic" for e in answer["entries"])
    assert answer["messages_left_out"] == 5 and answer["left_out_why"] == swarm_tools.NOT_PROVEN
    monkeypatch.setattr(directory, "agent_session_uuid", lambda agent_id: None)
    answer = await _ask(world, _pane("lead"), "worker")
    assert answer["messages_left_out"] == 5 and answer["left_out_why"] == swarm_tools.NOT_PROVEN


@pytest.mark.asyncio
async def test_paging_goes_on_past_a_page_whose_messages_were_left_out(world):
    everything = [e["id"] for e in (await _ask(world, _pane("worker"), "worker"))["entries"]]
    page = await _ask(world, READER, "worker", limit=2)
    assert page["entries"] == [] and page["messages_left_out"] == 2 and page["cursor"] == everything[-1]
    later = _send("stranger", "worker", "gossip: again")
    page = await _ask(world, READER, "worker", since=page["cursor"])
    assert page["entries"] == [] and page["messages_left_out"] == 1 and page["cursor"] == later
    own = await _ask(world, _pane("worker"), "worker", since=everything[-1])
    assert [e["id"] for e in own["entries"]] == [later] and own["cursor"] == later


@pytest.mark.asyncio
async def test_a_credential_the_one_line_summary_cuts_in_half_is_starred_too(world):
    part = lambda n: base64.urlsafe_b64encode(secrets.token_bytes(n)).decode().rstrip("=")  # noqa: E731
    token = f"eyJ{part(24)}.eyJ{part(90)}.{part(32)}"
    sent = _send("stranger", "worker", f"use {token}")
    entry = next(e for e in (await _ask(world, _pane("worker"), "worker"))["entries"] if e["id"] == sent)
    assert token[:20] not in json.dumps(entry) and entry["text"].startswith("use ")
