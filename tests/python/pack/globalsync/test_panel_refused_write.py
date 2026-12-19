
from __future__ import annotations

from tests.lifecycle_helpers import add_row  # noqa: F401

# ruff: noqa: E402
from src.core.pack.globalsync import panel, panel_apply, panel_merge
from src.core.ui_preferences.constants import MAX_FOLDS
from src.core.ui_preferences.drawer_arrangement import DrawerArrangement
from tests.python.pack.globalsync.test_panel_sync import add_project, open_conn

IID, ALPHA = "iid-receiver", "iid-alpha"


def test_a_refused_store_write_leaves_the_ledger_so_old_pins_are_not_restamped(tmp_path, monkeypatch):
    clock = [100]
    monkeypatch.setattr(panel_merge, "now_ms", lambda: clock[0])
    ledger = tmp_path / "stamps.json"
    with open_conn(tmp_path / "r") as conn:
        add_row(conn, uuid="sess-1", name="carnivore_api", epoch=1)
        conn.commit()
        current = {"pinned": ["sess-1"]}
        panel_merge.doc_for_send(conn, current, IID, ledger, member=True)
        clock[0] = 200
        panel_merge.doc_for_send(conn, {"pinned": []}, IID, ledger, member=True)
        clock[0] = 300
        doc = panel_merge.doc_for_send(conn, {"pinned": []}, IID, ledger, member=True)
        stamp_before = panel_merge.Ledger(ledger).stamp("a:pinned")
        fields_before = panel_merge.Ledger(ledger).fields
        undo = panel_merge.arrangement_checkpoint(ledger)
        clock[0] = 400
        doc["arrangement"] = {**doc["arrangement"], "pinned": [[IID, "sess-1"]]}
        doc["stamps"]["a:pinned"] = [400, ALPHA]
        _report, new = panel_merge.receive(conn, doc, IID, {"pinned": []}, ledger, from_main=True)
        assert new["pinned"] == ["sess-1"]
        assert panel_merge.Ledger(ledger).stamp("a:pinned") == (400, ALPHA)
        undo()
        assert panel_merge.Ledger(ledger).fields == fields_before
        clock[0] = 500
        panel_merge.doc_for_send(conn, {"pinned": []}, IID, ledger, member=True)
        assert panel_merge.Ledger(ledger).stamp("a:pinned") == stamp_before


def test_run_locked_calls_on_refused_for_a_rejected_write_only(tmp_path):
    class Result:
        def __init__(self, status, values=None):
            self.status, self.values, self.detail = status, values, "at most 100 band orders"

    class Store:
        def __init__(self, result):
            self.result = result

        def read(self):
            return {"values": {}}

        def update(self, _changes):
            return self.result

    calls = []
    with open_conn(tmp_path / "r") as conn:
        for result, expect in ((Result("rejected_invalid"), ["refused"]), (Result("committed", {"drawer_arrangement": {"v": 1}}), ["commit"])):
            calls.clear()
            panel_apply.run_locked(Store(result), lambda: _Conn(conn),
                                   lambda c, i, cur: ({}, {"v": 1}), lambda c, v, i: calls.append("commit"), on_refused=lambda: calls.append("refused"))
            assert calls == expect


class _Conn:

    def __init__(self, conn):
        self._c = conn

    def __getattr__(self, name):
        return getattr(self._c, name) if name != "close" else (lambda: None)

    def __enter__(self):
        return self._c

    def __exit__(self, *exc):
        return False


def test_merge_drops_stale_bands_and_stays_within_the_store_limit(tmp_path):
    with open_conn(tmp_path / "r") as conn:
        pid = add_project(conn, "Carn", "/Users/a/carn")
        conn.commit()
        stale = {f"p:{9000 + n}": ["u"] for n in range(99)}
        current = {"pinned": [], "bands": {**stale, f"p:{pid}": ["u"], "terminals": ["t"]}}
        _report, new = panel.apply(conn, {"v": panel.VERSION, "arrangement": {"pinned": [], "order": [], "bands": {"rogue": []}}}, IID, current)
        assert not any(k in new["bands"] for k in stale)
        assert f"p:{pid}" in new["bands"] and "rogue" in new["bands"]
        assert len(new["bands"]) <= MAX_FOLDS
        DrawerArrangement.model_validate(new)
