
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional, Set

import pytest

from src.core.deepsearch.query import tokens_of
from src.plugins.save.offload import offload_routes, restore_routes
from src.plugins.save.offload.e2e import db_copy, listing, mirror, model as M, runner
from src.plugins.sdk import offloaded_marker
from src.plugins.sdk import session_chains as sdk
from src.plugins.sdk.session_chains import ChainSnapshot, RunningScan, SessionFacts
from tests.python.cplugs.save.vault_helpers import World

ID = {n: f"00000000-0000-4000-8000-{i:012x}" for i, n in enumerate(["c1", "c2", "c3"], 1)}
TYPED = {n: f"please move the {n} wombat ledger into vault folder number {i} today" for i, n in enumerate(ID, 1)}


def _body(name: str) -> bytes:
    return (b'{"type":"user","message":{"role":"user","content":"%s"},"uuid":"u1"}\n' % TYPED[name].encode()
            + b'{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"done"}]},"uuid":"a1"}\n'
            + b'{"type":"user","message":{"role":"user","content":"ok thanks"},"uuid":"u2"}\n')


def _snapshot(sessions: tuple = ("S1",)) -> ChainSnapshot:
    facts = tuple(SessionFacts(s, "t", 1, "local", "stopped", "closed_by_user", False, False, ID["c3"] if s == "S1" else None, 0.0)
                  for s in sessions)
    return ChainSnapshot(facts, {ID["c3"]: frozenset({ID["c2"]}), ID["c2"]: frozenset({ID["c1"]})})


def _sqlite(path: Path, rows: int = 50) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)")
        conn.executemany("INSERT INTO t (body) VALUES (?)", [("x" * 500,) for _ in range(rows)])


def _offload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: Optional[Dict[str, bytes]] = None) -> World:
    world = World(tmp_path)
    os.chmod(world.state, 0o700)
    for n in ID:
        world.write_conversation((prefix or {}).get(n, b"") + _body(n), conv=ID[n], subagents=1, tool_results=1)
    old = time.time() - 3 * 86400
    for path in [p for p in world.home.rglob("*") if p.is_file()]:
        os.utime(path, (old, old))
    for n in ID:
        world.capture(ID[n])
    monkeypatch.setattr(sdk, "read_snapshot", lambda: _snapshot())
    monkeypatch.setattr(sdk, "read_running", lambda: RunningScan(frozenset(), 0))
    for mod in (offload_routes, restore_routes):
        monkeypatch.setattr(mod.RUNTIME, "vault", lambda: world.vault)
        monkeypatch.setattr(mod.RUNTIME, "sources", lambda: world.sources)
    monkeypatch.setenv("HOME", str(tmp_path / "fakehome"))
    offload_routes._run("S1", False)
    shutil.copytree(world.vault.root, tmp_path / "usb" / "vault")
    _sqlite(world.state / db_copy.APP_DB)
    _sqlite(world.state / db_copy.CACHE_DB)
    monkeypatch.setattr(runner, "_snapshot", lambda _copy: (_snapshot(), ""))
    return world


@pytest.fixture
def offloaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return _offload(tmp_path, monkeypatch)


class TextIndex:

    def __init__(self, missing: Set[str] = frozenset(), on_disk: Set[str] = frozenset()) -> None:
        self.missing, self.on_disk = missing, on_disk
        self.asked: List[Optional[str]] = []

    async def __call__(self, q: str, conversation_id: Optional[str]) -> Dict:
        self.asked.append(conversation_id)
        wanted = " ".join(tokens_of(q))
        groups = [{"conversation_id": ID[n], "hits": [{"from_backup": ID[n] not in self.on_disk}]}
                  for n, text in TYPED.items()
                  if ID[n] not in self.missing and wanted in " ".join(tokens_of(text)) and conversation_id in (None, ID[n])]
        return {"groups": groups}


def _run(world: World, tmp_path: Path, search: TextIndex, **kw) -> Dict:
    opts = runner.Options(vault=world.vault.root, state=world.state, scratch=kw.pop("scratch", tmp_path / "scratch"), report=tmp_path / "report.json",
                          mirror=kw.pop("mirror", tmp_path / "usb" / "vault"), search=search, **kw)
    report = runner.run(opts)
    runner.write_report(report, opts.report)
    return report


def _status(report: Dict, check: str, name: Optional[str] = None) -> Dict[str, str]:
    found = {item["conversation_id"]: item["status"] for item in report["lines"] if item["check"] == check}
    return found[ID[name]] if name else found


def _tree(root: Path) -> Dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def test_a_clean_offload_passes_every_check_and_writes_nothing_live(offloaded: World, tmp_path: Path) -> None:
    before = _tree(offloaded.state)
    report = _run(offloaded, tmp_path, TextIndex())
    assert report["overall"] == M.PASS and report["conversations"] == 3
    assert report["totals"][M.CHECK_VAULT] == {M.PASS: 3, M.FAIL: 0, M.UNKNOWN: 0}
    for check in (M.CHECK_SEARCH, M.CHECK_LISTING, M.CHECK_MIRROR, M.CHECK_RESTORE):
        assert report["totals"][check][M.PASS] == 3, check
    assert report["totals"][M.CHECK_DATABASE][M.PASS] == 1 and report["totals"][M.CHECK_SEARCH_INDEX][M.PASS] == 1
    assert _tree(offloaded.state) == before
    assert (tmp_path / "report.json").is_file() and runner.exit_code(report) == 0
    assert TYPED["c1"] not in (tmp_path / "report.json").read_text(), "no conversation content in the report"


def test_a_missing_vault_chunk_fails_the_vault_check_and_the_probe_is_never_a_pass(offloaded: World, tmp_path: Path) -> None:
    entry = offloaded.vault.manifests.newest(ID["c2"]).main()  # type: ignore[union-attr]
    found = offloaded.vault.blobs.find(entry.chunks[0].sha256)
    assert found is not None
    found[0].rename(tmp_path / "moved-chunk")
    report = _run(offloaded, tmp_path, TextIndex())
    assert _status(report, M.CHECK_VAULT, "c2") == M.FAIL and _status(report, M.CHECK_VAULT, "c1") == M.PASS
    assert _status(report, M.CHECK_SEARCH, "c2") == M.UNKNOWN
    assert report["overall"] == M.FAIL and runner.exit_code(report) == 1


def test_a_bad_line_the_source_already_had_is_a_note_and_never_hides_a_real_fault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _offload(tmp_path, monkeypatch, prefix={"c2": b"[REDACTED-LOG]\n"})
    report = _run(world, tmp_path, TextIndex())
    line = next(i for i in report["lines"] if i["check"] == M.CHECK_VAULT and i["conversation_id"] == ID["c2"])
    assert line["status"] == M.PASS and "note: " in line["reason"] and "1 line(s) are not valid JSON" in line["reason"]
    assert "REDACTED-LOG" not in (tmp_path / "report.json").read_text(), "no conversation content in the report"
    assert _status(report, M.CHECK_SEARCH, "c2") == M.PASS and report["overall"] == M.PASS
    entry = world.vault.manifests.newest(ID["c2"]).main()  # type: ignore[union-attr]
    found = world.vault.blobs.find(entry.chunks[0].sha256)
    assert found is not None
    found[0].rename(tmp_path / "moved-chunk")
    assert _status(_run(world, tmp_path, TextIndex(), scratch=tmp_path / "scratch-two"), M.CHECK_VAULT, "c2") == M.FAIL


def test_a_run_over_one_conversation_restores_it_once(offloaded: World, tmp_path: Path) -> None:
    report = _run(offloaded, tmp_path, TextIndex(), slice=(3, 0))
    assert report["conversations"] == 1
    assert report["totals"][M.CHECK_RESTORE] == {M.PASS: 1, M.FAIL: 0, M.UNKNOWN: 0} and report["overall"] == M.PASS


def test_a_search_miss_fails_the_probe(offloaded: World, tmp_path: Path) -> None:
    index = TextIndex(missing={ID["c2"]})
    report = _run(offloaded, tmp_path, index)
    assert _status(report, M.CHECK_SEARCH, "c2") == M.FAIL and _status(report, M.CHECK_SEARCH, "c1") == M.PASS
    assert ID["c2"] in index.asked, "the miss was asked again by id before it failed"


def test_a_hit_read_from_disk_fails_the_probe(offloaded: World, tmp_path: Path) -> None:
    report = _run(offloaded, tmp_path, TextIndex(on_disk={ID["c3"]}))
    assert _status(report, M.CHECK_SEARCH, "c3") == M.FAIL


def test_a_chunk_missing_on_the_mirror_fails_the_mirror_check(offloaded: World, tmp_path: Path) -> None:
    sha = offloaded.vault.manifests.newest(ID["c1"]).main().chunks[0].sha256  # type: ignore[union-attr]
    path = next((tmp_path / "usb" / "vault" / "blobs").rglob(f"{sha}*"))
    path.rename(tmp_path / "gone-from-mirror")
    report = _run(offloaded, tmp_path, TextIndex())
    assert _status(report, M.CHECK_MIRROR, "c1") == M.FAIL and _status(report, M.CHECK_VAULT, "c1") == M.PASS


def test_a_corrupt_mirror_chunk_fails_deep_and_a_changed_mirror_manifest_fails_either_way(offloaded: World, tmp_path: Path) -> None:
    sha = offloaded.vault.manifests.newest(ID["c1"]).main().chunks[0].sha256  # type: ignore[union-attr]
    path = next((tmp_path / "usb" / "vault" / "blobs").rglob(f"{sha}*"))
    path.write_bytes(bytes(len(path.read_bytes())))
    unit_dir = tmp_path / "usb" / "vault" / "manifests" / ID["c2"]
    manifest = next(unit_dir.glob("*.json"))
    manifest.write_text(manifest.read_text() + " ")
    report = _run(offloaded, tmp_path, TextIndex())
    assert _status(report, M.CHECK_MIRROR, "c1") == M.FAIL and _status(report, M.CHECK_MIRROR, "c2") == M.FAIL
    shallow = _run(offloaded, tmp_path, TextIndex(), mirror_deep=False, scratch=tmp_path / "scratch-shallow")
    assert _status(shallow, M.CHECK_MIRROR, "c1") == M.PASS, "shallow mode checks presence and size only (its stated limit)"
    assert _status(shallow, M.CHECK_MIRROR, "c2") == M.FAIL


def test_an_absent_mirror_is_unknown_and_never_a_pass(offloaded: World, tmp_path: Path) -> None:
    report = _run(offloaded, tmp_path, TextIndex(), mirror=tmp_path / "not-mounted")
    assert set(_status(report, M.CHECK_MIRROR).values()) == {M.UNKNOWN}
    assert {i["reason"] for i in report["lines"] if i["check"] == M.CHECK_MIRROR} == {mirror.UNREACHABLE}
    assert report["overall"] == M.UNKNOWN and runner.exit_code(report) == 3


def test_a_corrupt_database_fails_the_check_on_its_copy(offloaded: World, tmp_path: Path) -> None:
    (offloaded.state / db_copy.APP_DB).write_bytes(b"this is not a sqlite file at all" * 200)
    cache = offloaded.state / db_copy.CACHE_DB
    data = bytearray(cache.read_bytes())
    data[4096:8192] = b"\xff" * 4096
    cache.write_bytes(bytes(data))
    report = _run(offloaded, tmp_path, TextIndex())
    statuses = {i["check"]: i["status"] for i in report["lines"] if i["conversation_id"] == M.INSTALL}
    assert statuses == {M.CHECK_DATABASE: M.FAIL, M.CHECK_SEARCH_INDEX: M.FAIL}
    assert report["overall"] == M.FAIL


def test_a_database_that_opens_but_has_a_broken_index_fails_on_its_copy(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    with sqlite3.connect(state / db_copy.APP_DB) as conn:
        conn.executescript("CREATE TABLE t(a INTEGER); CREATE INDEX i ON t(a); CREATE TABLE u(x); CREATE INDEX j ON u(x);")
        conn.executemany("INSERT INTO t VALUES (?)", [(n,) for n in range(100)])
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'j'").fetchone()[0]
        conn.execute("PRAGMA writable_schema = ON")
        conn.execute("UPDATE sqlite_master SET rootpage = ? WHERE name = 'i'", (root,))
    (app_line, _cache) = db_copy.copy_state(state, tmp_path / "copies").lines
    assert app_line.status == M.FAIL and "integrity_check" in app_line.reason


def test_a_missing_database_is_unknown(tmp_path: Path) -> None:
    result = db_copy.copy_state(tmp_path / "empty-state", tmp_path / "copies")
    assert {item.status for item in result.lines} == {M.UNKNOWN}


def _row(name: str, group: List[str]) -> Dict:
    return {"conversation_id": ID[name], "state": "offloaded", "group": group, "error": "", "error_code": ""}


def _marker(*names: str, sessions: tuple = ("S1",)) -> offloaded_marker.Marker:
    return offloaded_marker.Marker({ID[n]: offloaded_marker.MarkerRow(sessions, 10) for n in names})


def test_the_listing_check_fails_on_each_disagreement_and_is_unknown_when_unread() -> None:
    clean = listing.inputs_from(_marker("c1", "c2", "c3"), _snapshot())
    assert listing.check_listing(_row("c1", ["S1"]), clean).status == M.PASS
    assert listing.check_listing({**_row("c1", ["S1"]), "state": "failed"}, clean).status == M.FAIL
    assert listing.check_listing(_row("c1", ["S1"]), listing.inputs_from(_marker("c2"), _snapshot())).status == M.FAIL
    no_session = listing.inputs_from(_marker("c1", sessions=("S9",)), _snapshot())
    assert "gone" in listing.check_listing(_row("c1", ["S9"]), no_session).reason
    extra = listing.inputs_from(_marker("c1", sessions=()), _snapshot())
    assert listing.check_listing(_row("c1", []), extra).status == M.FAIL, "S1's lineage holds c1 but the ledger names no session"
    unread = listing.inputs_from(_marker("c1"), None, "OperationalError")
    assert listing.check_listing(_row("c1", ["S1"]), unread).status == M.UNKNOWN


def test_an_unreadable_ledger_cannot_run(tmp_path: Path) -> None:
    with pytest.raises(runner.LedgerNotRead):
        runner.read_ledger(tmp_path)
    from scripts.maintenance import offload_e2e_report

    code = offload_e2e_report.main(["--vault", str(tmp_path), "--state", str(tmp_path), "--scratch", str(tmp_path / "s"),
                                    "--report", str(tmp_path / "r.json")])
    assert code == 2 and not (tmp_path / "r.json").exists()


def test_a_sliced_run_merges_into_the_whole_and_a_failure_in_one_part_survives(offloaded: World, tmp_path: Path) -> None:
    index = TextIndex(missing={ID["c2"]})
    parts = [_run(offloaded, tmp_path, index, slice=(2, rem), reuse_copies=rem == 1) for rem in (0, 1)]
    assert [p["conversations"] for p in parts] == [2, 1]
    merged = runner.merge_reports(parts)
    assert merged["conversations"] == 3 and merged["overall"] == M.FAIL
    assert _status(merged, M.CHECK_SEARCH, "c2") == M.FAIL and len(_status(merged, M.CHECK_VAULT)) == 3
    assert merged["totals"][M.CHECK_DATABASE] == {M.PASS: 1, M.FAIL: 0, M.UNKNOWN: 0}
    bad = {**parts[1], "lines": [dict(i, status=M.FAIL) if i["check"] == M.CHECK_DATABASE else i for i in parts[1]["lines"]]}
    assert runner.merge_reports([parts[0], bad])["totals"][M.CHECK_DATABASE][M.FAIL] == 1
