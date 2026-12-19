
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any, FrozenSet, List

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.plugins.save import offload_mcp
from src.plugins.save.offload import batch, batch_card, batch_routes
from src.plugins.save.offload import constants as C
from src.plugins.save.offload.eligibility import ConversationVerdict, SessionVerdict
from src.plugins.sdk import ToolError
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import RunningScan
from tests.python.cplugs.save.offload.fleet import build_fleet, conv_id, ledger_of

START = offload_mcp.TOOLS["save_offload_batch_start"]


@pytest.fixture(autouse=True)
def fresh_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batch_routes, "RUNNER", batch.BatchRunner())
    monkeypatch.setattr(batch_routes, "make_pace", lambda: Throttle(sleep=lambda s: None))


def in_use(monkeypatch: pytest.MonkeyPatch, *sessions: int) -> None:
    held: FrozenSet[str] = frozenset(conv_id(i) for i in sessions)
    monkeypatch.setattr(sdk, "read_running", lambda: RunningScan(held, 0))


def prepare(args: dict) -> Any:
    return asyncio.run(START.prepare(None, None, args))


def run_handler(args: dict) -> Any:
    out = asyncio.run(START.handler(None, None, args))
    assert batch_routes.RUNNER.join(timeout=60)
    return out


def offloaded(world: Any) -> set:
    return set(ledger_of(world).read()) if ledger_of(world).path.exists() else set()


def test_only_the_prepared_session_moves_when_an_older_one_becomes_eligible(tmp_path, monkeypatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 4)
    in_use(monkeypatch, 1)
    args, sentence = prepare({"max_sessions": 1})
    assert args["session_uuids"] == ["S2"] and list(args["conversations"]) == ["S2"] and '"title 2"' in sentence
    in_use(monkeypatch)
    assert batch_routes.plan_verdicts(1, 30)[0].session_uuid == "S1", "the scenario must really make an older session eligible"
    run_handler(args)
    assert offloaded(world) == {conv_id(2)} and world.transcript(conv_id(1)).exists()


def test_the_handler_refuses_without_pinned_sessions_and_never_plans(tmp_path, monkeypatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 3)
    for bad in ({}, {"max_sessions": 10, "idle_days": 30}, {"session_uuids": []}, {"session_uuids": ["S1"]}, {"session_uuids": ["S1"], "conversations": {"S2": [conv_id(2)]}}):
        with pytest.raises(ToolError, match=C.CODE_NO_PINNED_SESSIONS):
            asyncio.run(START.handler(None, None, bad))
    assert batch_routes.RUNNER.latest() is None and not offloaded(world)


def test_a_pinned_session_that_became_ineligible_is_skipped_and_nothing_replaces_it(tmp_path, monkeypatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 4)
    args, _ = prepare({"session_uuids": ["S2", "S3"]})
    in_use(monkeypatch, 2)
    run_handler(args)
    done = batch_routes.RUNNER.latest()
    assert [(i.session_uuid, i.status) for i in done.items] == [("S2", C.ITEM_SKIPPED), ("S3", C.ITEM_OFFLOADED)] and done.items[0].code in C.BATCH_SKIP_CODES
    assert offloaded(world) == {conv_id(3)} and done.state == C.BATCH_DONE


def test_an_unknown_or_ineligible_name_is_refused_before_any_card_naming_it(tmp_path, monkeypatch) -> None:
    build_fleet(tmp_path, monkeypatch, 3)
    with pytest.raises(ToolError, match=r"unknown_session.*ghost"):
        prepare({"session_uuids": ["S1", "ghost"]})
    in_use(monkeypatch, 2)
    with pytest.raises(ToolError, match=r"not_eligible.*S2.*in_use"):
        prepare({"session_uuids": ["S1", "S2"]})
    assert batch_routes.RUNNER.latest() is None


def test_an_empty_plan_is_refused_before_any_card(tmp_path, monkeypatch) -> None:
    build_fleet(tmp_path, monkeypatch, 3)
    with pytest.raises(ToolError, match=C.CODE_NOTHING_TO_OFFLOAD):
        prepare({"max_sessions": 10, "idle_days": 90})
    with pytest.raises(ToolError, match=C.CODE_BAD_TARGETS):
        prepare({"session_uuids": []})


def test_explicit_names_are_not_filtered_by_idle_days(tmp_path, monkeypatch) -> None:
    build_fleet(tmp_path, monkeypatch, 2)
    args = prepare({"session_uuids": ["S1"], "idle_days": 90})[0]
    assert args["session_uuids"] == ["S1"] and args["idle_days"] == 90


def test_the_card_names_every_session_with_its_size_and_the_total(tmp_path, monkeypatch) -> None:
    build_fleet(tmp_path, monkeypatch, 3)
    args, sentence = prepare({"session_uuids": ["S3", "S1"]})
    assert args["session_uuids"] == ["S3", "S1"]
    verdicts = batch_routes.named_verdicts(["S3", "S1"])
    for v in verdicts:
        assert batch_card.label(v) in sentence and batch_card.human_size(v.bytes) in sentence
    assert sentence.index('"title 3"') < sentence.index('"title 1"')
    assert batch_card.human_size(sum(v.bytes for v in verdicts)) + " in all" in sentence and "up to" not in sentence and "more" not in sentence.split(":")[0]


def test_duplicates_are_dropped_and_the_order_is_kept(tmp_path, monkeypatch) -> None:
    build_fleet(tmp_path, monkeypatch, 4)
    args, _ = prepare({"session_uuids": ["S3", " S1", "S3"]})
    assert args["session_uuids"] == ["S3", "S1"]
    run_handler(args)
    assert [i.session_uuid for i in batch_routes.RUNNER.latest().items] == ["S3", "S1"]


def test_a_list_too_long_to_name_in_full_is_refused_with_a_smaller_stage(tmp_path, monkeypatch) -> None:
    build_fleet(tmp_path, monkeypatch, 12)
    base = sdk.read_snapshot()
    monkeypatch.setattr(sdk, "read_snapshot", lambda: replace(base, sessions=tuple(replace(s, title="t" * 100) for s in base.sessions)))
    with pytest.raises(ToolError) as caught:
        prepare({"max_sessions": 12})
    text = str(caught.value)
    assert C.CODE_STAGE_TOO_LONG in text and "smaller stage" in text and "and 1" not in text and "more" not in text.replace("or more", "")
    assert prepare({"max_sessions": 3})[1].count("[") == 3


def _verdict(title: Any, shared: bool = False) -> SessionVerdict:
    owners = ("S9", "S8") if shared else ("S9",)
    conv = ConversationVerdict("c1", True, True, (), 2048, 1, "p", owners, 1.0)
    return SessionVerdict("abcdef0123456789", title, 1, True, (), (conv,), 2048, 1.0)


def test_titles_are_one_line_clipped_and_fall_back_to_the_short_id() -> None:
    line = batch_card.label(_verdict("fix\nFAKE ROW ‮evil"))
    assert "\n" not in line and "‮" not in line and line.endswith("[abcdef01]")
    assert batch_card.label(_verdict("x" * 500)).count("x") == batch_card.TITLE_MAX - 3
    assert batch_card.label(_verdict(None)) == f'"{batch_card.UNTITLED}" [abcdef01]'
    plain, shared = batch_card.sentence([_verdict("a")]), batch_card.sentence([_verdict("a", shared=True)])
    assert "also held" not in plain and "(also held by other sessions)" in shared and "2.0 KB" in shared and "closed" not in shared


def test_two_different_lists_are_two_requests() -> None:
    assert START.dedupe_by == ("session_uuids", "conversations")


def test_the_http_route_offloads_exactly_the_named_sessions_in_order_and_skips_an_unknown_one(tmp_path, monkeypatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 4)
    out = batch_routes.start_batch(None, 30, ["S3", "ghost", "S1"])
    assert out.planned == 3 and batch_routes.RUNNER.join(timeout=60)
    items = [(i.session_uuid, i.status, i.code) for i in batch_routes.RUNNER.latest().items]
    assert items == [("S3", C.ITEM_OFFLOADED, ""), ("ghost", C.ITEM_SKIPPED, C.CODE_UNKNOWN_SESSION), ("S1", C.ITEM_OFFLOADED, "")]
    assert offloaded(world) == {conv_id(3), conv_id(1)}


def test_the_http_body_needs_a_stage_or_names_and_an_empty_list_never_falls_back(tmp_path, monkeypatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 3)
    with pytest.raises(ValidationError):
        batch_routes.BatchBody()
    with pytest.raises(HTTPException) as caught:
        batch_routes.start_batch(None, 30, [])
    assert caught.value.status_code == 400 and caught.value.detail["code"] == C.CODE_BAD_TARGETS
    assert batch_routes.RUNNER.latest() is None and not offloaded(world)
    assert batch_routes.BatchBody(max_sessions=5).session_uuids is None


def test_the_oldest_stage_still_works_and_the_card_names_it(tmp_path, monkeypatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 4)
    args, sentence = prepare({"max_sessions": 2})
    assert len(args["session_uuids"]) == 2 and all(f'"title {s[1:]}"' in sentence for s in args["session_uuids"])
    run_handler(args)
    assert offloaded(world) == {conv_id(int(s[1:])) for s in args["session_uuids"]}
