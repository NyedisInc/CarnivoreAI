
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable, Dict, List, Sequence, Tuple

import pytest

from src.plugins.save.offload import agy_live, offload_routes, restore_routes
from src.plugins.save.offload.ledger import Ledger
from src.plugins.save.vault.identity import Identity
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.save.agy_helpers import AGY_ID, Agy, LOGS, rows_in, sha  # noqa: F401
from tests.python.cplugs.save.vault_helpers import World

LONG_AGO = time.time() - 3 * 86400


class FakeLsof:

    def __init__(self) -> None:
        self.open_paths: List[str] = []
        self.open_when_in: List[str] = []
        self.fail = False
        self.calls = 0

    def __call__(self, paths: Sequence[str]) -> Tuple[int, str]:
        self.calls += 1
        if self.fail:
            raise OSError("lsof not found")
        held = [p for p in paths if p in self.open_paths or any(part in p for part in self.open_when_in)]
        return (0, "4242\n") if held else (1, "")


def age_everything(agy: Agy) -> None:
    for path in agy.home.rglob("*"):
        if path.is_file():
            os.utime(path, (LONG_AGO, LONG_AGO))


def closed_conversation(agy: Agy, rows: int = 5) -> Path:
    _t, db = agy.conversation(rows=rows)
    agy.close()
    agy.live.clear()
    age_everything(agy)
    agy.world.vault.capture(agy.plan(), Identity(), "backfill")
    return db


@pytest.fixture
def lsof(monkeypatch: pytest.MonkeyPatch) -> FakeLsof:
    fake = FakeLsof()
    monkeypatch.setattr(agy_live, "_run_lsof", fake)
    return fake


def install(agy: Agy, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Dict[str, object]:
    world: World = agy.world
    os.chmod(world.state, 0o700)
    snapshot = ChainSnapshot((SessionFacts("S1", "agy work", 1, "local", "stopped", "closed_by_user", False, False, AGY_ID, LONG_AGO),), {})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot)
    monkeypatch.setattr(sdk, "read_running", lambda: RunningScan(frozenset(), 0))
    for routes in (offload_routes, restore_routes):
        monkeypatch.setattr(routes.RUNTIME, "vault", lambda: world.vault)
        monkeypatch.setattr(routes.RUNTIME, "sources", lambda: agy.sources)
    monkeypatch.setenv("HOME", str(tmp_path / "fakehome"))
    return {"snapshot": snapshot, "ledger": Ledger(world.vault.root, world.state)}


def tree_of(home: Path) -> Dict[str, str]:
    return {str(p.relative_to(home)): sha(p) for p in sorted(home.rglob("*")) if p.is_file()}
