
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, FrozenSet, List, Optional, Sequence, Tuple

import pytest

from src.core.crosstalk import bus
from src.plugins.save import offload_restore_port as port_mod
from src.plugins.save.offload import batch as batch_mod
from src.plugins.save.offload import constants as C
from src.plugins.save.offload import ledger as ledger_mod
from src.plugins.save.offload import routes as offload_routes
from src.plugins.sdk import ports, session_wakes
from src.plugins.sdk.blob_codec import Throttle
from src.plugins.sdk.session_chains import ChainSnapshot
from tests.python.cplugs.save.offload.test_asleep_idle import _asleep_snapshot, _world
from src.plugins.save.offload.eligibility import Evaluator
from tests.python.cplugs.save.offload.test_eligibility import ID, facts

DAY = 86400.0


def test_the_auto_restore_lock_wait_fits_inside_the_crosstalk_wake_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: List[Tuple[Any, ...]] = []
    monkeypatch.setattr(port_mod.restore_routes, "run_restore", lambda *a: seen.append(a) or (_ for _ in ()).throw(RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        port_mod._run("conv-1")
    assert seen == [(None, "conv-1", False, C.AUTO_RESTORE_LOCK_WAIT_SECONDS)]
    assert 0 < C.AUTO_RESTORE_LOCK_WAIT_SECONDS < bus.WAKE_WAIT_S


def test_a_restore_waits_for_a_running_offload_and_then_gets_the_lock() -> None:
    assert ledger_mod.OPERATION.acquire(blocking=False)
    releaser = threading.Timer(0.3, ledger_mod.OPERATION.release)
    releaser.start()
    try:
        assert ledger_mod.acquire_for_restore(0.0) is False
        started = time.monotonic()
        assert ledger_mod.acquire_for_restore(5.0) is True
        assert 0.2 < time.monotonic() - started < 3.0
        ledger_mod.release_for_restore()
    finally:
        releaser.join()


def test_a_batch_yields_to_a_waiting_restore_before_each_session(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[float] = []
    monkeypatch.setattr(batch_mod.ledger_mod, "yield_to_restores", lambda max_seconds, poll: calls.append(max_seconds))
    runner = batch_mod.BatchRunner()
    runner.start(["S1", "S2"], lambda _s: batch_mod.StepResult(True), max_sessions=2, idle_days=30, pace=Throttle(sleep=lambda _s: None))
    runner.join(timeout=10)
    assert calls == [C.BATCH_YIELD_MAX_SECONDS] * 2


def test_a_yield_holds_while_a_restore_waits_and_ends_when_it_has_the_lock() -> None:
    assert ledger_mod.OPERATION.acquire(blocking=False)
    waiter = threading.Thread(target=lambda: (ledger_mod.acquire_for_restore(5.0) and ledger_mod.release_for_restore()))
    waiter.start()
    deadline = time.monotonic() + 2
    while ledger_mod._WAITING == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    started = time.monotonic()
    ledger_mod.yield_to_restores(0.3, 0.01)
    assert time.monotonic() - started >= 0.25
    ledger_mod.OPERATION.release()
    waiter.join(timeout=5)
    started = time.monotonic()
    ledger_mod.yield_to_restores(5.0, 0.01)
    assert time.monotonic() - started < 0.5


def test_a_yield_also_holds_while_a_restore_holds_the_lock() -> None:
    assert ledger_mod.acquire_for_restore(0.0)
    started = time.monotonic()
    ledger_mod.yield_to_restores(0.3, 0.01)
    assert time.monotonic() - started >= 0.25
    threading.Timer(0.2, ledger_mod.release_for_restore).start()
    started = time.monotonic()
    ledger_mod.yield_to_restores(5.0, 0.01)
    assert 0.1 < time.monotonic() - started < 2.0 and not ledger_mod.OPERATION.locked()


def test_an_asleep_session_with_a_scheduled_wake_is_not_offloadable(tmp_path: Path) -> None:
    world = _world(tmp_path, 31)
    snap = _asleep_snapshot(31)

    def verdict(wakes: Optional[FrozenSet[str]]) -> Any:
        return Evaluator(snap, *_parts(world), time.time(), wakes=wakes).session("S1")

    assert verdict(frozenset({"S1"})).reasons == (C.REASON_WAKE_SCHEDULED,)
    assert verdict(None).reasons == (C.REASON_WAKE_SCHEDULED,)
    assert verdict(frozenset()).offloadable
    young = _asleep_snapshot(10)
    ev = Evaluator(young, *_parts(_world(tmp_path / "y", 10)), time.time(), wakes=frozenset({"S1"}))
    assert ev.session("S1").reasons == (C.REASON_ASLEEP,)


def _parts(world: Any) -> Tuple[Any, Any, Any]:
    from src.plugins.save.vault.units import Scanner
    from src.plugins.sdk.session_chains import RunningScan
    return RunningScan(frozenset(), 0), Scanner(world.sources), world.vault


class _FakeWakes:

    def __init__(self, answer: FrozenSet[str] = frozenset(), error: Optional[Exception] = None) -> None:
        self.answer, self.error, self.asked = answer, error, []

    def scheduled(self, sessions: Sequence[Tuple[str, Optional[int]]]) -> FrozenSet[str]:
        self.asked.append(list(sessions))
        if self.error:
            raise self.error
        return self.answer


def test_the_install_read_asks_core_only_about_asleep_sessions_and_fails_closed() -> None:
    snap = ChainSnapshot((facts("S1", ID["d1"], asleep=True, source="slept_by_user"), facts("S2", ID["e1"])), {}, {})
    fake = _FakeWakes(frozenset({"S1"}))
    ports.register(session_wakes.PORT, fake)
    try:
        assert offload_routes._scheduled_wakes(snap) == frozenset({"S1"}) and fake.asked == [[("S1", 1)]]
        ports.register(session_wakes.PORT, _FakeWakes(error=RuntimeError("down")))
        assert offload_routes._scheduled_wakes(snap) is None
    finally:
        ports.unregister(session_wakes.PORT)
    assert offload_routes._scheduled_wakes(snap) is None
    assert offload_routes._scheduled_wakes(ChainSnapshot((facts("S2", ID["e1"]),), {}, {})) == frozenset()
