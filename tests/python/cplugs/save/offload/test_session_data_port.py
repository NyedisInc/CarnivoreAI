
from __future__ import annotations

import time
from pathlib import Path

import pytest

from src.plugins.save import session_data_port
from src.plugins.save.offload import constants as C
from src.plugins.save.offload.ledger import Entry
from src.plugins.save.service import RUNTIME
from src.plugins.sdk import ports, session_chains as sdk, session_data
from src.plugins.sdk.session_chains import ChainSnapshot, SessionFacts
from tests.python.cplugs.save.offload.fleet import build_fleet, conv_id, ledger_of
from tests.python.cplugs.save.vault_helpers import jsonl

DAY = 86400.0


def _read(world, monkeypatch, rows) -> session_data.SaveSessionData:
    snapshot = ChainSnapshot(tuple(rows), {})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot)
    monkeypatch.setattr(RUNTIME, "vault", lambda: world.vault)
    monkeypatch.setattr(RUNTIME, "sources", lambda: world.sources)
    monkeypatch.setattr(session_data_port, "_project_names", lambda state_dir: {1: "carnivore"})
    return session_data_port.SessionData().read()


def _row(uuid: str, conv: str) -> SessionFacts:
    return SessionFacts(uuid, f"title {uuid}", 1, "local", "stopped", "closed_by_user", False, False, conv, time.time() - 40 * DAY)


def test_covered_behind_and_none_are_told_apart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 2)
    with world.transcript(conv_id(2)).open("ab") as handle:
        handle.write(b'{"type":"user","message":"later"}\n')
    world.write_conversation(jsonl(5, seed=9), conv=conv_id(3), subagents=0, tool_results=0)
    data = _read(world, monkeypatch, [_row("S1", conv_id(1)), _row("S2", conv_id(2)), _row("S3", conv_id(3))])
    assert data.unavailable is None
    assert [data.sessions[s].backup for s in ("S1", "S2", "S3")] == ["covered", "behind", "none"]
    assert all(data.sessions[s].bytes_on_disk and data.sessions[s].bytes_on_disk > 0 for s in ("S1", "S2", "S3"))
    assert data.sessions["S1"].project == "carnivore" and data.sessions["S1"].offload_state is None


def test_an_offloaded_session_carries_its_hold_and_is_covered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 1)
    at = time.time() - 2 * DAY
    ghost = conv_id(50)
    ledger_of(world).put(Entry(ghost, ghost, "claude", None, "p1", "sha", 3, 700, group=["S9"], state=C.STATE_OFFLOADED, offloaded_at=at, holding_dir="/held/x"))
    purged = conv_id(51)
    ledger_of(world).put(Entry(purged, purged, "claude", None, "p2", "sha", 1, 50, group=["S8"], state=C.STATE_OFFLOADED, offloaded_at=at, holding_dir="", purged_at=at + 1))
    data = _read(world, monkeypatch, [_row("S1", conv_id(1)), _row("S9", ghost), _row("S8", purged)])
    held = data.sessions["S9"]
    assert (held.offload_state, held.backup, held.offloaded_bytes, held.bytes_on_disk) == ("offloaded", "covered", 700, None)
    assert held.hold_until == pytest.approx(at + C.HOLD_SECONDS)
    assert data.sessions["S8"].hold_until is None and data.sessions["S8"].offload_state == "offloaded"


def test_a_session_gone_from_the_rows_is_still_listed_from_the_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = build_fleet(tmp_path, monkeypatch, 1)
    ghost = conv_id(60)
    ledger_of(world).put(Entry(ghost, ghost, "claude", None, "p1", "sha", 1, 10, group=["GONE"], state=C.STATE_OFFLOADED, offloaded_at=time.time() - DAY, holding_dir="/h"))
    data = _read(world, monkeypatch, [_row("S1", conv_id(1))])
    assert data.sessions["GONE"].offload_state == "offloaded" and data.sessions["GONE"].title is None


def test_an_unreadable_vault_is_unavailable_never_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins.save.vault.location import VaultUnavailable

    world = build_fleet(tmp_path, monkeypatch, 1)

    def away():
        raise VaultUnavailable("the drive is not mounted")

    monkeypatch.setattr(sdk, "read_snapshot", lambda: ChainSnapshot((_row("S1", conv_id(1)),), {}))
    monkeypatch.setattr(RUNTIME, "vault", away)
    data = session_data_port.SessionData().read()
    assert data.unavailable == "vault_unavailable" and data.sessions == {}


def test_the_plugin_offers_the_port_at_start_and_withdraws_it_at_stop() -> None:
    import inspect

    from src.plugins import save

    assert "ports.register(session_data.PORT, SessionData())" in inspect.getsource(save._start)
    assert "ports.unregister(session_data.PORT)" in inspect.getsource(save._stop)
    ports.register(session_data.PORT, session_data_port.SessionData())
    assert isinstance(session_data.get(), session_data_port.SessionData)
    ports.unregister(session_data.PORT)
    assert session_data.get() is None


def test_a_session_that_is_only_an_earlier_part_of_anothers_history_is_marked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pure = session_data_port.history_of({"T": ("c2", "c1"), "S": ("c1",), "H": ("h",), "A": ("a2", "h"), "B": ("b2", "h")}, {"T": "c2", "S": "c1", "H": "h", "A": "a2", "B": "b2"})
    assert pure == {"S": "T"}
    world = build_fleet(tmp_path, monkeypatch, 2)
    rows = [_row("S1", conv_id(1)), _row("S2", conv_id(2))]
    snapshot = ChainSnapshot(tuple(rows), {conv_id(2): frozenset({conv_id(1)})})
    monkeypatch.setattr(sdk, "read_snapshot", lambda: snapshot)
    monkeypatch.setattr(RUNTIME, "vault", lambda: world.vault)
    monkeypatch.setattr(RUNTIME, "sources", lambda: world.sources)
    monkeypatch.setattr(session_data_port, "_project_names", lambda state_dir: {})
    data = session_data_port.SessionData().read()
    assert data.sessions["S1"].history_of == "S2" and data.sessions["S2"].history_of is None
    assert [c[0] for c in data.sessions["S2"].conversations] == [conv_id(2), conv_id(1)]
