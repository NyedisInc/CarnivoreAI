
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from typing import Dict, Iterable, Mapping, Optional

import pytest

from src.core.attention.registry_record import REG_OK, REG_UNREADABLE, RegistryRecord, _empty_record
from src.plugins.host import current_conversations as measure
from src.plugins.save.offload import constants as C
from src.plugins.save.offload import offload_routes, restore_routes
from src.plugins.save.offload.eligibility import Evaluator
from src.plugins.save.offload.ledger import Ledger
from src.plugins.save.vault.units import Scanner
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.save.vault_helpers import World, jsonl

ID = {n: f"00000000-0000-4000-8000-{i:012x}" for i, n in enumerate(["c1", "c2", "c3", "d1"], 1)}
OLD = 3 * 86400
TMUX = "t1"
START = "Wed Dec  2 10:00:00 2026"
PID = 4242


def live_row(current: Optional[str] = ID["c3"], tmux: Optional[str] = TMUX) -> SessionFacts:
    return SessionFacts(session_uuid="L", title="rotated", project_id=1, host_key="local", lifecycle="running", lifecycle_source=None, archived=False,
                        asleep=False, claude_session_uuid=current, last_active_epoch=time.time(), tmux_name=tmux)


def snapshot(*extra: SessionFacts, current: Optional[str] = ID["c3"], tmux: Optional[str] = TMUX) -> ChainSnapshot:
    return ChainSnapshot((live_row(current, tmux), *extra), {ID["c3"]: frozenset({ID["c2"]}), ID["c2"]: frozenset({ID["c1"]})},
                         {} if current else {"L": frozenset({ID["c2"]})})


def running(measured: Mapping[str, str] = {TMUX: ID["c3"]}, held: Iterable[str] = (ID["c3"],)) -> RunningScan:
    return RunningScan(frozenset(held), 0, current_by_tmux=dict(measured))


def settle(world: World, convs: Iterable[str], age: float = OLD) -> None:
    for conv in convs:
        world.write_conversation(jsonl(5, seed=int(conv[-2:], 16)), conv=conv, subagents=1, tool_results=1)
    old = time.time() - age
    for path in [p for p in world.home.rglob("*") if p.is_file()]:
        os.utime(path, (old, old))
    for conv in convs:
        world.capture(conv)


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    os.chmod(w.state, 0o700)
    settle(w, ID.values())
    return w


def evaluate(world: World, snap: ChainSnapshot, scan: RunningScan) -> Evaluator:
    return Evaluator(snap, scan, Scanner(world.sources), world.vault, time.time())


def test_the_current_conversation_stays_blocked_and_the_retired_ones_may_go(world: World) -> None:
    ev = evaluate(world, snapshot(), running())
    by_id = {c.conversation_id: c for c in ev.session("L").conversations}  # type: ignore[union-attr]
    assert not by_id[ID["c3"]].eligible and C.REASON_CURRENT in by_id[ID["c3"]].reasons and C.REASON_LIVE not in by_id[ID["c3"]].reasons
    assert by_id[ID["c2"]].eligible and by_id[ID["c1"]].eligible and by_id[ID["c2"]].reasons == ()
    verdict = ev.session("L")
    assert verdict is not None and verdict.offloadable and verdict.keeps == (ID["c3"],)
    assert verdict.bytes == by_id[ID["c1"]].bytes + by_id[ID["c2"]].bytes


def test_a_retired_conversation_must_be_quiet_for_the_full_window(world: World) -> None:
    recent = time.time() - 3600
    for path in world.transcript(ID["c2"]).parent.rglob(f"{ID['c2']}*"):
        os.utime(path, (recent, recent))
    ev = evaluate(world, snapshot(), running())
    by_id = {c.conversation_id: c for c in ev.session("L").conversations}  # type: ignore[union-attr]
    assert by_id[ID["c2"]].reasons == (C.REASON_NOT_QUIET,) and by_id[ID["c1"]].eligible
    assert not ev.session("L").offloadable  # type: ignore[union-attr]


@pytest.mark.parametrize("scan, snap", [
    (running(measured={}), snapshot()),
    (running(measured={TMUX: ID["d1"]}), snapshot()),
    (running(), snapshot(tmux=None)),
    (running(measured={TMUX: ID["c3"]}), snapshot(current=None)),
], ids=["no_record", "row_behind", "no_tmux_name", "no_row_current"])
def test_an_unmeasurable_current_conversation_blocks_the_whole_chain(world: World, scan: RunningScan, snap: ChainSnapshot) -> None:
    verdict = evaluate(world, snap, scan).session("L")
    assert verdict is not None and not verdict.offloadable and verdict.keeps == ()
    present = [c for c in verdict.conversations if c.on_disk]
    assert present and all(C.REASON_LIVE in c.reasons and not c.eligible for c in present)


def test_a_conversation_another_row_resumes_into_stays_blocked(world: World) -> None:
    other = SessionFacts("S2", "other", 1, "local", "stopped", "closed_by_user", False, False, ID["c2"], time.time() - OLD)
    verdict = evaluate(world, snapshot(other), running()).session("L")
    assert verdict is not None
    by_id = {c.conversation_id: c for c in verdict.conversations}
    assert by_id[ID["c2"]].reasons == (C.REASON_CURRENT,) and not verdict.offloadable


def test_a_closed_session_still_goes_whole_with_its_current_conversation(world: World) -> None:
    closed = SessionFacts("S9", "closed", 1, "local", "stopped", "closed_by_user", False, False, ID["d1"], time.time() - OLD)
    verdict = evaluate(world, ChainSnapshot((closed,)), running(measured={}, held=())).session("S9")
    assert verdict is not None and verdict.offloadable and verdict.keeps == () and verdict.reasons == ()


def record(session_uuid: str = ID["c3"], proc_start: Optional[str] = START, tmux: str = TMUX) -> RegistryRecord:
    base = _empty_record(REG_OK, "", tmux_name=tmux)
    return RegistryRecord(**{**vars(base), "pid": PID, "session_uuid": session_uuid, "proc_start": proc_start})


@pytest.mark.parametrize("index, alive, ps, expected", [
    ({TMUX: record()}, True, {PID: START}, {TMUX: ID["c3"]}),
    ({TMUX: record()}, True, {PID: "Wed Dec  2 11:30:00 2026"}, {}),
    ({TMUX: record()}, True, None, {}),
    ({TMUX: record(proc_start=None)}, True, {PID: START}, {}),
    ({TMUX: record()}, None, {PID: START}, {}),
    ({TMUX: _empty_record(REG_UNREADABLE, "two live records", tmux_name=TMUX)}, True, {PID: START}, {}),
], ids=["proven", "reused_pid", "ps_failed", "no_proc_start", "pid_unmeasured", "ambiguous"])
def test_the_current_conversation_is_measured_only_from_a_ps_proven_record(index: Dict[str, RegistryRecord], alive: Optional[bool],
                                                                           ps: Optional[Dict[int, str]], expected: Dict[str, str]) -> None:
    assert measure.current_by_tmux(index, is_running=lambda pid: alive, lstarts=lambda pids: ps) == expected


def digest(world: World) -> Dict[str, str]:
    return {str(p.relative_to(world.home)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(world.home.rglob("*")) if p.is_file()}


def test_offloading_a_live_session_moves_only_the_retired_conversations_and_restore_round_trips(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot())
    monkeypatch.setattr(sdk, "read_running", lambda: running())
    for module in (offload_routes, restore_routes):
        monkeypatch.setattr(module.RUNTIME, "vault", lambda: world.vault)
        monkeypatch.setattr(module.RUNTIME, "sources", lambda: world.sources)
    monkeypatch.setenv("HOME", str(tmp_path / "fakehome"))
    before = digest(world)
    out = offload_routes._run("L", False)
    assert sorted(c.conversation_id for c in out.conversations) == sorted([ID["c1"], ID["c2"]])
    assert world.transcript(ID["c3"]).exists() and not world.transcript(ID["c2"]).exists() and not world.transcript(ID["c1"]).exists()
    assert set(Ledger(world.vault.root, world.state).read()) == {ID["c1"], ID["c2"]}
    back = restore_routes.run_restore(None, ID["c2"], False)
    assert {c.status for c in back.conversations} == {"written"}
    restore_routes.run_restore("L", None, False)
    assert digest(world) == before and Ledger(world.vault.root, world.state).read() == {}


def test_every_reason_the_owner_can_be_shown_has_a_catalog_sentence() -> None:
    from src.plugins.save.offload import reason_text

    for code in C.REASONS:
        assert reason_text.reason_sentence(code) != reason_text.REASON_KEY_PREFIX + code, code
    detail = reason_text.refusal_detail([C.REASON_CURRENT])
    assert detail.startswith("this session cannot be offloaded now: ") and reason_text.reason_sentence(C.REASON_CURRENT) in detail
