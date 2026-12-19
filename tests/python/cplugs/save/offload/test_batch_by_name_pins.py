
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI

from src.core.mcp import pending, tools
from src.core.mcp.approvals import runtime as approval_runtime
from src.core.mcp.caller import AgentCaller
from src.plugins.host import runtime
from src.plugins.save import offload_mcp
from src.plugins.save.offload import batch, batch_card, batch_routes, list_routes, offload_routes, restore_routes
from src.plugins.save.offload import constants as C
from src.plugins.save.offload.eligibility import SessionVerdict
from src.plugins.sdk import ToolError
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk import transcript_files as tf
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.owner import turn_on
from tests.python.cplugs.save.offload.fleet import build_fleet, conv_id, ledger_of, store_settings
from tests.python.cplugs.save.offload.test_batch_by_name import offloaded, prepare, run_handler
from tests.python.cplugs.save.offload.test_retired_conversations import ID, OLD, running, snapshot, world  # noqa: F401
from tests.python.cplugs.save.vault_helpers import World

TOOL = "save_offload_batch_start"
CALLER = AgentCaller("ses_1", "cloude_a", "ses_1")


@pytest.fixture(autouse=True)
def fresh_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch_routes, "RUNNER", batch.BatchRunner())
    monkeypatch.setattr(batch_routes, "make_pace", lambda: Throttle(sleep=lambda s: None))


def point_at(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for module in (offload_routes, restore_routes, list_routes):
        monkeypatch.setattr(module.RUNTIME, "vault", lambda: world.vault)
        monkeypatch.setattr(module.RUNTIME, "sources", lambda: world.sources)
    monkeypatch.setenv("HOME", str(tmp_path / "fakehome"))
    monkeypatch.setattr(tf, "state_dir", lambda: world.state)
    store_settings(monkeypatch, offloadEnabled=True)


@pytest.fixture
def live(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:  # noqa: F811
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot())
    monkeypatch.setattr(sdk, "read_running", lambda: running())
    point_at(world, monkeypatch, tmp_path)
    return world


def stop_l(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = SessionFacts("L", "rotated", 1, "local", "stopped", "closed_by_user", False, False, ID["c3"], time.time() - OLD)
    stopped = ChainSnapshot((closed,), {ID["c3"]: frozenset({ID["c2"]}), ID["c2"]: frozenset({ID["c1"]})}, {})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: stopped)
    monkeypatch.setattr(sdk, "read_running", lambda: RunningScan(frozenset(), 0))


def test_a_session_that_stopped_after_the_card_is_skipped_whole_and_its_current_conversation_stays(live: World, monkeypatch: pytest.MonkeyPatch) -> None:
    args, _ = prepare({"session_uuids": ["L"]})
    assert args["conversations"] == {"L": sorted([ID["c1"], ID["c2"]])}
    stop_l(monkeypatch)
    run_handler(args)
    [item] = batch_routes.RUNNER.latest().items
    assert (item.session_uuid, item.status, item.code) == ("L", C.ITEM_SKIPPED, C.CODE_CHAIN_CHANGED)
    assert all(live.transcript(ID[n]).exists() for n in ("c1", "c2", "c3")) and not offloaded(live)


def test_a_running_session_says_its_current_conversation_stays_and_only_the_older_ones_move(live: World) -> None:
    args, card = prepare({"session_uuids": ["L"]})
    assert '"rotated" [L]' in card and "(current conversation stays)" in card and "closed" not in card and "1 session " in card
    run_handler(args)
    assert offloaded(live) == {ID["c1"], ID["c2"]} and live.transcript(ID["c3"]).exists()
    assert batch_routes.RUNNER.latest().items[0].status == C.ITEM_OFFLOADED


def test_a_smaller_set_still_moves(live: World) -> None:
    args, _ = prepare({"session_uuids": ["L"]})
    for path in [p for p in live.home.rglob("*") if p.is_file() and ID["c1"] in str(p)]:
        path.unlink()
    run_handler(args)
    assert [(i.status, i.conversations) for i in batch_routes.RUNNER.latest().items] == [(C.ITEM_OFFLOADED, 1)] and offloaded(live) == {ID["c2"]}


def test_a_caller_cannot_supply_its_own_conversations(live: World) -> None:
    args, _ = prepare({"session_uuids": ["L"], "conversations": {"L": [ID["c3"], "evil"]}})
    assert args["conversations"] == {"L": sorted([ID["c1"], ID["c2"]])}
    with pytest.raises(ToolError, match=C.CODE_NO_PINNED_SESSIONS):
        asyncio.run(offload_mcp.TOOLS[TOOL].handler(None, None, {"session_uuids": ["L"], "conversations": {}}))
    assert not offloaded(live)


def _verdict(title: str) -> SessionVerdict:
    return SessionVerdict("abcdef0123456789", title, 1, True, (), (), 10, 1.0)


def test_a_title_imitating_card_text_stays_inside_its_quotes() -> None:
    line = batch_card.label(_verdict('x" | "fake" [00000000] 99 GB\\\nnext'))
    quoted, tail = line.rsplit(" [", 1)
    assert json.loads(quoted) == 'x" | "fake" [00000000] 99 GB\\ next' and tail == "abcdef01]"
    assert "\n" not in line
    for title, shown in (("\u0301\u0301abc", '"abc"'), ('a "\u0301b', '"a \\"b"'), ("a \u0301b", '"a b"')):
        assert line_of(title) == shown, title
    assert batch_card.label(_verdict("e\u0301cole")).startswith('"\u00e9cole"')


def line_of(title: str) -> str:
    return batch_card.label(_verdict(title)).rsplit(" [", 1)[0]


def host_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(pending, "_store", pending.PendingActions())
    monkeypatch.setattr(pending, "MAX_WAIT_SECONDS", 0.05)
    app = FastAPI()
    host = runtime.install(app, tmp_path / "host")
    turn_on(host, "save")
    app.state.session_manager = SimpleNamespace(list_session_infos=lambda: asyncio.sleep(0, result=[]))
    manager = SimpleNamespace(app=app, gate_waited=True, list_session_infos=app.state.session_manager.list_session_infos)
    store = pending.get_store()
    store.set_runtime(lambda item: approval_runtime.recheck(app, item), lambda item: approval_runtime.replay(app, item))
    return manager


def ask(manager: Any, args: dict) -> dict:
    result = asyncio.run(tools.call_tool(manager, CALLER, TOOL, args))
    return {"error": result["content"][0]["text"]} if result.get("isError") else json.loads(result["content"][0]["text"])


def test_two_different_lists_are_two_cards_and_the_same_list_refreshes_one(tmp_path, monkeypatch) -> None:
    build_fleet(tmp_path, monkeypatch, 3)
    manager = host_setup(tmp_path, monkeypatch)
    assert ask(manager, {"session_uuids": ["S1"]})["status"] == "pending"
    assert ask(manager, {"session_uuids": ["S2"]})["status"] == "pending"
    assert len(pending.get_store().list()) == 2
    assert ask(manager, {"session_uuids": ["S1"]})["status"] == "pending"
    rows = pending.get_store().list()
    assert len(rows) == 2 and sorted(r["args"]["session_uuids"][0] for r in rows) == ["S1", "S2"]


def restored(manager: Any) -> Any:
    store = pending.get_store()
    item = store.get(store.list()[0]["id"])
    item.execute = None
    return item


def test_an_unchanged_replay_runs(live: World, tmp_path, monkeypatch) -> None:
    manager = host_setup(tmp_path, monkeypatch)
    assert ask(manager, {"session_uuids": ["L"]})["status"] == "pending"
    result = asyncio.run(pending.get_store().approve(restored(manager).id))
    assert result.status == pending.APPROVED, result.reason
    assert batch_routes.RUNNER.join(timeout=60) and offloaded(live) == {ID["c1"], ID["c2"]} and live.transcript(ID["c3"]).exists()


def test_a_replay_whose_pinned_set_changed_is_refused(live: World, tmp_path, monkeypatch) -> None:
    manager = host_setup(tmp_path, monkeypatch)
    assert ask(manager, {"session_uuids": ["L"]})["status"] == "pending"
    stop_l(monkeypatch)
    result = asyncio.run(pending.get_store().approve(restored(manager).id))
    assert result.status != pending.APPROVED and "changed" in (result.reason or ""), (result.status, result.reason)
    assert batch_routes.RUNNER.latest() is None and not offloaded(live) and live.transcript(ID["c3"]).exists()
