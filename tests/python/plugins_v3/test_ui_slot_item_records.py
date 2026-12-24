
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, List

import pytest

from src.plugins.host import item_records, runtime as host_runtime, state as owner_state, ui_slots
from src.plugins.host.sidecar_registry import SidecarDefinition
from tests.python.plugins_v3.test_ui_slots_routes_and_consent_m41b import _sidecar_def, _write_slot_plugin

SLOT = item_records.ITEM_RECORDS_SLOT
REASON = {f"ui.slot:{SLOT}": "Show each task the handoffs it queued", "taskmanager.hooks": "task manager records"}
GOOD = {"item_id": 2944, "title": "20261219-printer-reset", "state": "ran", "tone": "ok", "at": 1797700000.0}


def _world(tmp_path: Path) -> tuple[ui_slots.UiSlotRegistry, host_runtime.Host, SidecarDefinition, List[str]]:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    code_dir = tmp_path / "code" / "recorder"
    _write_slot_plugin(code_dir, "recorder", permission_reasons=REASON, contribute={SLOT: [{"label": "handoffs"}]})
    raw = json.loads((code_dir / "carnivore.json").read_text(encoding="utf-8"))
    raw["permissions"]["app"].append("taskmanager.hooks")
    (code_dir / "carnivore.json").write_text(json.dumps(raw), encoding="utf-8")
    sd = _sidecar_def(code_dir, state_dir, "recorder")
    owner_state.update(state_dir, sd.manifest, None, lambda st: replace(st, enabled=True, grants=("notify", "taskmanager.hooks"),
                                                                         ui_slot_grants=(SLOT,), digest=sd.manifest.code_digest))
    published: List[str] = []
    return ui_slots.UiSlotRegistry(state_dir), host_runtime.Host(state_dir, publish=published.append), sd, published


def _publish(reg: ui_slots.UiSlotRegistry, host: Any, sd: SidecarDefinition, items: Any) -> Any:
    return reg.publish("recorder", SLOT, items, host=host, definitions=[sd])


def _resolved(reg: ui_slots.UiSlotRegistry, host: Any, sd: SidecarDefinition) -> List[dict]:
    return [e["item"] for e in reg.resolve(host=host, definitions=[sd])["slots"].get(SLOT, [])]


def test_records_are_stored_resolved_and_pushed(tmp_path: Path) -> None:
    reg, host, sd, published = _world(tmp_path)
    assert _publish(reg, host, sd, [GOOD]) == [GOOD]
    assert _resolved(reg, host, sd) == [GOOD]
    assert published


def test_the_manifest_entry_only_requests_the_slot(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    assert _resolved(reg, host, sd) == []


def test_more_than_the_general_slot_cap_fits(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    many = [{**GOOD, "item_id": i} for i in range(1, 101)]
    assert len(_publish(reg, host, sd, many)) == 100


@pytest.mark.parametrize("bad,code", [
    ({**GOOD, "item_id": 0}, "bad_item_id"), ({**GOOD, "item_id": True}, "bad_item_id"), ({**GOOD, "tone": "red"}, "bad_tone"),
    ({**GOOD, "title": ""}, "bad_title"), ({**GOOD, "extra": 1}, "unknown_field"), ({**GOOD, "at": "now"}, "bad_at"),
])
def test_a_bad_record_is_refused(tmp_path: Path, bad: dict, code: str) -> None:
    reg, host, sd, _ = _world(tmp_path)
    with pytest.raises(ui_slots.UiSlotError) as exc:
        _publish(reg, host, sd, [bad])
    assert (exc.value.status, exc.value.code) == (422, code)


def test_too_many_records_are_refused(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    with pytest.raises(ui_slots.UiSlotError) as exc:
        _publish(reg, host, sd, [{**GOOD, "item_id": i} for i in range(1, item_records.MAX_ITEM_RECORDS + 2)])
    assert exc.value.code == "bad_slots"
