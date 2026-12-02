
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

from tests.lifecycle_helpers import add_row  # noqa: F401

# ruff: noqa: E402
from src.core.computers import direction
from src.core.federation.shadow_rows import shadow_uuid
from src.core.layouts import store as layouts_store
from src.core.pack.globalsync import mesh_panel, mesh_panel_doc, panel_apply
from src.core.pack.machines import capabilities as caps, config_state, restrictions
from src.core.pack.meshdata import gossip, hlc, panel_kind
from tests.python.pack.test_mesh_panel import Mesh, u36


@pytest.fixture()
def mesh_factory(tmp_path: Path, monkeypatch: Any) -> Any:
    monkeypatch.setattr(caps, "MESH_BUILD_ON", True)
    monkeypatch.setattr(direction, "contained", lambda _iid: False)
    monkeypatch.setattr(direction, "one_way_ids", lambda: [])
    monkeypatch.setattr(gossip, "STEPS", [])
    monkeypatch.setattr(
        config_state,
        "default",
        lambda: SimpleNamespace(
            restrictions=lambda: restrictions.Restrictions(may_receive_global_setup=False, may_receive_pack_ui=True)
        ),
    )

    async def quiet(_state: Any, _report: Any, _result: Any) -> bool:
        return False

    monkeypatch.setattr(panel_apply, "announce", quiet)
    return lambda *names, **kw: Mesh(tmp_path, *names, **kw)


def _session_row_ids(comp: Any, count: int) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    with closing(comp.db()) as conn:
        for i in range(1, count + 1):
            suuid = u36(100 + i)
            row_id = add_row(conn, uuid=suuid, name=f"term-{i}", epoch=1)
            out.append((row_id, suuid))
    return out


def _mirror_shadow_sessions(peer: Any, origin_iid: str, sessions: List[Tuple[int, str]]) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    with closing(peer.db()) as conn:
        for idx, (_rid, suuid) in enumerate(sessions, start=1):
            local_suuid = shadow_uuid(origin_iid, suuid)
            row_id = add_row(conn, uuid=local_suuid, name=f"shadow-{idx}", epoch=1)
            mapping[suuid] = row_id
    return mapping


def _build_large_shape(row_ids: List[int]) -> Dict[str, Any]:
    assert len(row_ids) >= 4
    g0 = [f"terminal:row:{r}" for r in row_ids[0:3]]
    g1 = [f"terminal:row:{r}" for r in row_ids[3:6]]
    g2 = [f"terminal:row:{r}" for r in row_ids[6:9]]
    g3 = [f"terminal:row:{r}" for r in row_ids[9:]]
    c1, c2, c3 = g1[0], g2[0], g3[0]
    return {
        "groups": {
            "terminal:@primary": {"tabs": g0},
            c1: {"tabs": g1},
            c2: {"tabs": g2},
            c3: {"tabs": g3},
        },
        "layout": {
            "collapsed": [],
            "heroCollapsed": False,
            "hidden": [
                "notes", "files", "scheduled-tasks", "keep-awake", "machine-stats", "changes",
                "task-manager-mk2", "task-manager-mk2-all", "tasks", "tasks-all", "bookmarks",
                "bookmarks-all", "pipeline", "automations", "automations-all", "shell", "timeline",
                "questions", "developer", "session-contents", "warroom", "projects",
                "running-sessions", "crosstalk",
            ],
            "rows": [
                {
                    "id": "r1",
                    "kind": "flex",
                    "size": 0.5,
                    "slots": [
                        {"fr": 0.34, "id": "terminal:@primary", "span": 2},
                        {"fr": 0.33, "id": c1, "span": 2},
                        {"fr": 0.33, "id": c2},
                    ],
                },
                {
                    "id": "r2",
                    "kind": "flex",
                    "reserved": [{"at": 0, "of": "terminal:@primary"}, {"at": 0, "of": c1}],
                    "size": 0.5,
                    "slots": [
                        {"fr": 0.5, "id": c3, "span": 2},
                        {"fr": 0.5, "id": "analytics:17bd7875-d66f-4365-bb80-043b62480589", "span": 2},
                    ],
                },
                {
                    "id": "r3",
                    "kind": "flex",
                    "reserved": [
                        {"at": 1, "of": c3},
                        {"at": 1, "of": "analytics:17bd7875-d66f-4365-bb80-043b62480589"},
                    ],
                    "size": 0.25,
                    "slots": [{"fr": 1, "id": "analytics:e01d6864-0bae-45a8-bcfb-47034b02ad22"}],
                },
            ],
            "v": 6,
        },
    }


def _layout_shape_and_rev(comp: Any, luuid: str) -> Tuple[Dict[str, Any], int]:
    with closing(comp.db()) as conn:
        row = conn.execute("SELECT shape, revision FROM layouts WHERE layout_uuid = ?", (luuid,)).fetchone()
    assert row is not None
    return json.loads(row[0]), int(row[1])


def test_panel_kind_validates_layout_shape_chunks() -> None:
    luuid = u36(1)
    tag = "0123456789abcdef"
    assert panel_kind.valid(f"ly:{luuid}:shape_chunks", None) is True
    assert panel_kind.valid(f"ly:{luuid}:shape_chunks", {"n": 2, "h": tag}) is True
    assert panel_kind.valid(f"ly:{luuid}:shape_chunks", {"n": 0, "h": tag}) is False
    assert panel_kind.valid(f"ly:{luuid}:shape_chunks", {"n": panel_kind.MAX_SHAPE_CHUNKS + 1, "h": tag}) is False
    assert panel_kind.valid(f"ly:{luuid}:shape_chunks", {"n": True, "h": tag}) is False
    assert panel_kind.valid(f"ly:{luuid}:shape_chunks", {"n": 2, "h": "not-hex"}) is False
    assert panel_kind.valid(f"ly:{luuid}:shape_chunks", {"n": 2, "h": tag, "extra": 1}) is False

    assert panel_kind.valid(f"ly:{luuid}:s.0", {"i": 0, "n": 2, "h": tag, "data": '{"a":1}'}) is True
    assert panel_kind.valid(f"ly:{luuid}:s.1", {"i": 1, "n": 2, "h": tag, "data": "x"}) is True
    assert panel_kind.valid(f"ly:{luuid}:s.1", {"i": 0, "n": 2, "h": tag, "data": "x"}) is False
    assert panel_kind.valid(f"ly:{luuid}:s.2", {"i": 2, "n": 2, "h": tag, "data": "x"}) is False
    assert panel_kind.valid(f"ly:{luuid}:s.0", {"i": 0, "n": 2, "h": tag, "data": ""}) is False
    assert panel_kind.valid(f"ly:{luuid}:s.0", {"i": 0, "n": 2, "h": tag, "data": "a" * 4096}) is False
    assert panel_kind.valid(f"ly:{luuid}:s.32", {"i": 32, "n": 33, "h": tag, "data": "x"}) is False
    assert panel_kind.valid(f"ly:{luuid}:s.01", {"i": 1, "n": 2, "h": tag, "data": "x"}) is False


def test_adding_terminal_past_4k_layout_shape_never_reverts_and_syncs_to_peer(mesh_factory: Any) -> None:
    m = mesh_factory("a", "b")
    a, b = m["a"], m["b"]
    all_sessions = _session_row_ids(a, 45)
    b_map = _mirror_shadow_sessions(b, a.iid, all_sessions)

    small_ids = [rid for rid, _ in all_sessions[:12]]
    small_shape = _build_large_shape(small_ids)
    with closing(a.db()) as conn:
        created = layouts_store.create_layout(conn, name="Working", shape=small_shape).layout
    assert created is not None
    luuid = created.layout_uuid
    m.seed_all()
    a.step()
    m.converge(("a", "b"))
    b.step()
    assert f"ly:{luuid}:shape" in a.rows()
    assert f"ly:{luuid}:shape_chunks" not in a.rows()

    big_ids = [rid for rid, _ in all_sessions[:45]]
    big_shape = _build_large_shape(big_ids)
    with closing(a.db()) as conn:
        updated = layouts_store.set_shape(conn, luuid, shape=big_shape, expected_revision=created.revision).layout
    assert updated is not None
    rev_after_edit = updated.revision

    m.now += 5000
    a.step()
    m.now += 5000
    a.step()

    shape_on_a, rev_on_a = _layout_shape_and_rev(a, luuid)
    assert rev_on_a == rev_after_edit, "mesh_panel must NOT overwrite local oversized layout shape or bump revision"
    last_slot = f"terminal:row:{big_ids[-1]}"
    assert any(last_slot in g["tabs"] for g in shape_on_a["groups"].values())
    assert f"ly:{luuid}:shape_chunks" in a.rows()
    meta = a.rows()[f"ly:{luuid}:shape_chunks"][0]
    assert meta["n"] >= 2
    for idx in range(meta["n"]):
        assert f"ly:{luuid}:s.{idx}" in a.rows()

    m.converge(("a", "b"))
    b.step()
    shape_on_b, _ = _layout_shape_and_rev(b, luuid)
    b_last_slot = f"terminal:row:{b_map[all_sessions[-1][1]]}"
    assert any(b_last_slot in g["tabs"] for g in shape_on_b["groups"].values())

    m.now += 5000
    with closing(a.db()) as conn:
        shrunk = layouts_store.set_shape(conn, luuid, shape=small_shape, expected_revision=rev_on_a).layout
    assert shrunk is not None
    a.step()
    m.now += 5000
    a.step()
    shape_on_a2, rev_on_a2 = _layout_shape_and_rev(a, luuid)
    assert rev_on_a2 == shrunk.revision
    assert not any(last_slot in g["tabs"] for g in shape_on_a2["groups"].values())
    m.converge(("a", "b"))
    b.step()
    shape_on_b2, _ = _layout_shape_and_rev(b, luuid)
    assert not any(b_last_slot in g["tabs"] for g in shape_on_b2["groups"].values())

    m.now += 5000
    with closing(a.db()) as conn:
        regrown = layouts_store.set_shape(conn, luuid, shape=big_shape, expected_revision=rev_on_a2).layout
    assert regrown is not None
    a.step()
    m.now += 5000
    a.step()
    shape_on_a3, rev_on_a3 = _layout_shape_and_rev(a, luuid)
    assert rev_on_a3 == regrown.revision
    assert any(last_slot in g["tabs"] for g in shape_on_a3["groups"].values())
    m.converge(("a", "b"))
    b.step()
    shape_on_b3, _ = _layout_shape_and_rev(b, luuid)
    assert any(b_last_slot in g["tabs"] for g in shape_on_b3["groups"].values())


def test_partial_chunk_arrival_keeps_local_shape_until_complete() -> None:
    luuid = u36(7)
    local_shape = {"layout": None, "groups": {"terminal:@primary": {"tabs": ["terminal:peer:a/b"]}}}
    stale_inline = {"layout": None, "groups": {"terminal:@primary": {"tabs": ["terminal:peer:a/old"]}}}
    tag = "abcdef0123456789"
    scalars = {
        f"ly:{luuid}:name": "Working",
        f"ly:{luuid}:shape": local_shape,
        f"ly:{luuid}:gone": False,
        "a:sections": None,
    }
    rows = {
        f"ly:{luuid}:name": ("Working", hlc.Stamp(100, 0, "iid-a")),
        f"ly:{luuid}:gone": (False, hlc.Stamp(100, 0, "iid-a")),
        f"ly:{luuid}:shape": (stale_inline, hlc.Stamp(100, 0, "iid-a")),
        f"ly:{luuid}:shape_chunks": ({"n": 2, "h": tag}, hlc.Stamp(200, 0, "iid-a")),
        f"ly:{luuid}:s.0": ({"i": 0, "n": 2, "h": tag, "data": '{"groups":'}, hlc.Stamp(200, 0, "iid-a")),
    }
    doc = mesh_panel_doc.build_doc(scalars, {}, rows)
    ly = next(item for item in doc["layouts"] if item["uid"] == luuid)
    assert ly["shape"] == local_shape


def test_observe_holds_back_unpublishable_local_scalar_instead_of_clobbering(mesh_factory: Any) -> None:
    m = mesh_factory("a")
    a = m["a"]
    m.seed_all()

    luuid = u36(9)
    stale_shape = {"layout": None, "groups": {"terminal:@primary": {"tabs": ["terminal:peer:a/old"]}}}
    ctx = mesh_panel.Ctx(m.stores["a"], m.signing["a"], m.lst(), a.iid, a.legacy)
    m.stores["a"].put_many("panel", [(f"ly:{luuid}:shape", stale_shape, hlc.Stamp(100, 0, a.iid))], m.signing["a"], m.lst())
    rows = a.rows()

    seen = mesh_panel.Seen(a.dir / "pack" / "mesh-panel-seen.json")
    seen.scalars[f"ly:{luuid}:shape"] = mesh_panel_doc.value_hash(stale_shape)

    oversized = {"layout": None, "groups": {"k": {"tabs": ["x" * 5000]}}}
    scalars = {f"ly:{luuid}:name": "Working", f"ly:{luuid}:shape": oversized, f"ly:{luuid}:gone": False}
    held = mesh_panel.observe(ctx, seen, scalars, {}, set(), rows)
    assert f"ly:{luuid}:shape" in held

    doc = mesh_panel_doc.build_doc(scalars, {}, a.rows(), held)
    ly = next(item for item in doc["layouts"] if item["uid"] == luuid)
    assert ly["shape"] == oversized
