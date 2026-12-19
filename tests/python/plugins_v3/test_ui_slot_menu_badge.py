
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.plugins.host import menu_badge, owner_switch, runtime as host_runtime, sidecar_registry, state as owner_state, ui_slots
from src.plugins.host.sidecar_services import build_services
from src.plugins.runtime import guards
from src.plugins.runtime.dispatch import HostDispatcher, HostServices, PluginContext
from src.plugins.runtime.owner_tokens import OwnerTokens
from src.plugins.host.sidecar_registry import SidecarDefinition
from tests.python.plugins_v3.test_ui_slots_routes_and_consent_m41b import _sidecar_def, _write_slot_plugin

SLOT = "menu.badge"
REASON = {f"ui.slot:{SLOT}": "Show my handoff count on my menu row"}


def _world(tmp_path: Path, *, grant: bool = True, static_count: int = 0) -> tuple[ui_slots.UiSlotRegistry, host_runtime.Host, SidecarDefinition, List[str]]:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    code_dir = tmp_path / "code" / "badger"
    _write_slot_plugin(code_dir, "badger", permission_reasons=REASON, contribute={SLOT: [{"count": static_count}]})
    sd = _sidecar_def(code_dir, state_dir, "badger")
    owner_state.update(
        state_dir,
        sd.manifest,
        None,
        lambda st: replace(
            st,
            enabled=True,
            grants=("notify",),
            ui_slot_grants=(SLOT,) if grant else (),
            digest=sd.manifest.code_digest,
        ),
    )
    published: List[str] = []
    host = host_runtime.Host(state_dir, publish=published.append)
    return ui_slots.UiSlotRegistry(state_dir), host, sd, published


def _publish(reg: ui_slots.UiSlotRegistry, host: Any, sd: SidecarDefinition, items: Any) -> Any:
    return reg.publish("badger", SLOT, items, host=host, definitions=[sd])


def _resolved(reg: ui_slots.UiSlotRegistry, host: Any, sd: SidecarDefinition) -> List[dict]:
    return [e["item"] for e in reg.resolve(host=host, definitions=[sd])["slots"].get(SLOT, [])]


def test_good_count_is_stored_and_resolved(tmp_path: Path) -> None:
    reg, host, sd, published = _world(tmp_path)
    assert _publish(reg, host, sd, [{"count": 7}]) == [{"count": 7}]
    assert _resolved(reg, host, sd) == [{"count": 7}]
    assert published


@pytest.mark.parametrize("items", [[], [{"count": 0}]])
def test_empty_and_zero_clear(tmp_path: Path, items: list) -> None:
    reg, host, sd, _ = _world(tmp_path)
    _publish(reg, host, sd, [{"count": 4}])
    assert _publish(reg, host, sd, items) == []
    assert _resolved(reg, host, sd) == []


@pytest.mark.parametrize("bad", [-1, "3", 1.5, True, None, menu_badge.MAX_MENU_BADGE_COUNT + 1])
def test_bad_count_is_refused(tmp_path: Path, bad: Any) -> None:
    reg, host, sd, _ = _world(tmp_path)
    with pytest.raises(ui_slots.UiSlotError) as exc:
        _publish(reg, host, sd, [{"count": bad}])
    assert (exc.value.status, exc.value.code) == (422, "bad_count")


def test_missing_count_and_extra_keys_are_refused(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    with pytest.raises(ui_slots.UiSlotError) as no_count:
        _publish(reg, host, sd, [{}])
    assert no_count.value.code == "bad_count"
    with pytest.raises(ui_slots.UiSlotError) as extra:
        _publish(reg, host, sd, [{"count": 1, "label": "x"}])
    assert (extra.value.status, extra.value.code) == (422, "unknown_field")


def test_two_items_are_refused(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    with pytest.raises(ui_slots.UiSlotError) as exc:
        _publish(reg, host, sd, [{"count": 1}, {"count": 2}])
    assert (exc.value.status, exc.value.code) == (422, "too_many_items")


def test_without_consent_it_is_refused(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path, grant=False)
    with pytest.raises(ui_slots.UiSlotError) as exc:
        _publish(reg, host, sd, [{"count": 1}])
    assert (exc.value.status, exc.value.code) == (403, "not_granted")


def test_clear_plugin_drops_the_count(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    _publish(reg, host, sd, [{"count": 3}])
    reg.clear_plugin("badger", host=host)
    assert _resolved(reg, host, sd) == []


def test_static_contribution_is_accepted_and_listing_it_in_ui_slots_does_not_make_the_plugin_its_owner(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    code_dir = tmp_path / "code" / "claimer"
    _write_slot_plugin(
        code_dir, "claimer", slots=[SLOT], permission_reasons=REASON, contribute={SLOT: [{"count": 0}]}
    )
    sd = _sidecar_def(code_dir, state_dir, "claimer")
    owner_state.update(
        state_dir,
        sd.manifest,
        None,
        lambda st: replace(st, enabled=True, grants=("notify",), ui_slot_grants=(SLOT,), digest=sd.manifest.code_digest),
    )
    host = host_runtime.Host(state_dir, publish=[].append)
    reg = ui_slots.UiSlotRegistry(state_dir)
    assert SLOT not in reg.sync([sd], host=host)
    assert reg.resolve(host=host, definitions=[sd])["slots"].get(SLOT) is None


def test_the_largest_count_is_accepted(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    top = menu_badge.MAX_MENU_BADGE_COUNT
    assert _publish(reg, host, sd, [{"count": top}]) == [{"count": top}]


def test_a_manifest_count_is_only_the_request_and_never_a_standing_badge(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path, static_count=5)
    assert _resolved(reg, host, sd) == []
    _publish(reg, host, sd, [{"count": 2}])
    assert _resolved(reg, host, sd) == [{"count": 2}]


def _set_state(sd: SidecarDefinition, state_dir: Path, **changes: Any) -> None:
    owner_state.update(state_dir, sd.manifest, None, lambda st: replace(st, **changes))


def test_a_pause_hides_the_count_and_the_resume_brings_it_back_with_no_new_publish(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    paused = [False]
    sup = SimpleNamespace(is_paused=lambda pid: paused[0], state=lambda pid: "running")
    _publish(reg, host, sd, [{"count": 6}])
    paused[0] = True
    assert reg.resolve(host=host, definitions=[sd], supervisor=sup)["slots"].get(SLOT) is None
    paused[0] = False
    assert [e["item"] for e in reg.resolve(host=host, definitions=[sd], supervisor=sup)["slots"][SLOT]] == [{"count": 6}]


def test_safe_mode_hides_the_count_and_leaving_it_brings_it_back(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    _publish(reg, host, sd, [{"count": 6}])
    assert reg.resolve(host=host, definitions=[sd], safe_mode_active=True)["slots"].get(SLOT) is None
    assert _resolved(reg, host, sd) == [{"count": 6}]


def test_turning_the_plugin_off_drops_the_count_for_good(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    _publish(reg, host, sd, [{"count": 6}])
    _set_state(sd, tmp_path / "state", enabled=False)
    assert _resolved(reg, host, sd) == []
    _set_state(sd, tmp_path / "state", enabled=True)
    assert _resolved(reg, host, sd) == []


def test_revoking_the_grant_drops_the_count_for_good(tmp_path: Path) -> None:
    reg, host, sd, _ = _world(tmp_path)
    _publish(reg, host, sd, [{"count": 6}])
    _set_state(sd, tmp_path / "state", ui_slot_grants=())
    assert _resolved(reg, host, sd) == []
    _set_state(sd, tmp_path / "state", ui_slot_grants=(SLOT,))
    assert _resolved(reg, host, sd) == []


@pytest.mark.asyncio
async def test_the_error_frame_a_sidecar_gets_names_the_exact_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    code_dir = tmp_path / "code" / "badger"
    other = "badger.extra"
    _write_slot_plugin(
        code_dir,
        "badger",
        permission_reasons={**REASON, f"ui.slot:{other}": "a slot nobody owns"},
        contribute={SLOT: [{"count": 0}], other: [{"id": "x", "label": "X"}]},
    )
    sd = _sidecar_def(code_dir, state_dir, "badger")
    owner_state.update(
        state_dir,
        sd.manifest,
        None,
        lambda st: replace(st, enabled=True, grants=("notify",), ui_slot_grants=(SLOT, other), digest=sd.manifest.code_digest),
    )
    owner_switch.write(state_dir, True)
    host = host_runtime.Host(state_dir, publish=lambda _topic: None)
    fake_reg = SimpleNamespace(listed=lambda: [sd], find=lambda pid: sd if pid == "badger" else None)
    monkeypatch.setattr(sidecar_registry, "current", lambda: fake_reg)
    monkeypatch.setattr(sidecar_registry, "find", fake_reg.find)
    monkeypatch.setattr(host_runtime, "listed", lambda: (sd,))
    monkeypatch.setattr(host_runtime, "find", fake_reg.find)
    sup = SimpleNamespace(state=lambda _pid: "running", is_paused=lambda _pid: False)
    services = build_services(
        host=host, app=SimpleNamespace(state=SimpleNamespace()), state_dir=lambda: state_dir, supervisor_getter=lambda: sup
    )
    dispatcher = HostDispatcher(HostServices(activity=lambda _entry: None, ui_slot_publish=services["ui_slot_publish"]), OwnerTokens())
    ctx = PluginContext(
        plugin_id="badger",
        install_key="inst-badger",
        data_dir=sd.folder,
        granted=frozenset((*sd.manifest.permissions, f"ui.slot:{SLOT}", f"ui.slot:{other}")),
    )

    async def frame_for(slot: str, items: Any) -> dict:
        try:
            outcome: Any = await dispatcher.handle(ctx, "ui.slot.publish", {"slot": slot, "items": items})
        except guards.Refused as exc:
            outcome = exc
        return json.loads(dispatcher.reply(7, outcome))["error"]

    unknown = await frame_for(other, [{"id": "x", "label": "X"}])
    assert (unknown["message"], unknown["data"]) == ("invalid_params", {"reason": "unknown_slot"})
    assert (await frame_for(SLOT, [{"count": -1}]))["data"] == {"reason": "bad_count"}
    assert (await frame_for(SLOT, [{"count": 1}, {"count": 2}]))["data"] == {"reason": "too_many_items"}
    assert (await frame_for(SLOT, [{"count": 1, "x": 1}]))["data"] == {"reason": "unknown_field"}
