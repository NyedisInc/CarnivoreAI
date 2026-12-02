
from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx
from fastapi import FastAPI

from src.api import catalog_cplug_gates
from src.api.auth import require_auth
from src.plugins.host import dev_lease, identity, owner_switch, registry_store, routes as host_routes, runtime, sidecar_boot, sidecar_registry
from src.plugins.host import state as owner_state, update_consent
from src.plugins.host.update_consent import HeldSet
from src.plugins.runtime.supervisor import Supervisor

NAME, ITEM = "clock", "acme/clock"
BASE = f"/api/v1/cplugs/{NAME}"
HOST = "api.example.com"
TOOL = {"name": "clock_now", "description": "The time.", "gate": "read", "inputSchema": {"type": "object"}}


def manifest(version: str, *, write: List[str] = ("notify",), hosts: List[str] = (HOST,), methods: List[str] = ("GET",)) -> Dict[str, Any]:
    reasons = {p: f"needs {p}" for p in write}
    return {
        "schema": 2, "kind": "plugin", "id": NAME, "name": "Clock", "description": "Tells the time.", "version": version,
        "api_version": 1, "min_app_version": "1.12.20", "author": "acme", "license": "MIT", "tier": "catalog",
        "icon": "plug", "default_enabled": False, "run": {"cmd": ["python3", "main.py"], "mode": "rpc"},
        "permissions": {"write": list(write), "reasons": reasons,
                        "network": [{"host": h, "reason": "time source", "methods": list(methods)} for h in hosts]},
        "mcp": {"tools": [TOOL]}, "owns": {}, "data": [],
    }


def lay(state: Path, raw: Dict[str, Any], answer: str) -> None:
    root = state / "plugins" / NAME
    root.mkdir(parents=True, exist_ok=True)
    (root / "carnivore.json").write_text(json.dumps(raw))
    (root / "main.py").write_text(f"print({answer!r})\n")


def scenario(tmp_path: Path, monkeypatch: Any, body: Callable[[Any], Awaitable[None]], first: Optional[Dict[str, Any]] = None) -> None:
    state = tmp_path / "state"
    state.mkdir()
    lay(state, first or manifest("1.0.0"), "v1")
    identity.register_install(state, NAME, ITEM, {d.id for d in runtime.definitions()})
    owner_switch.write(state, True)
    started: List[Any] = []

    async def fake_spawn(self: Supervisor, spec: Any) -> str:
        started.append(spec)
        self._state[spec.ctx.plugin_id] = "running"
        return "running"

    monkeypatch.setattr(Supervisor, "_spawn", fake_spawn)

    async def go() -> None:
        app = FastAPI()
        host = runtime.install(app, state)
        host.publish = lambda *_: None
        rt = sidecar_boot.SidecarRuntime(host, app, asyncio.get_running_loop(), env_safe=lambda: False, app_version="9.9.9")
        rt._ledger_rows = lambda: [SimpleNamespace(item_id=ITEM, kind="cplug", source_index_url="https://i.example/v1", publisher_key_id="K")]

        async def no_index() -> None:
            return None

        rt.index.ensure = no_index
        rt.supervisor.set_safe_mode(False)
        rt.supervisor.override_index(NAME, True)
        app.state.sidecar_runtime = rt
        app.state.services = SimpleNamespace(settings_reader=SimpleNamespace(state_dir=lambda: state))
        rt.load_registry()
        app.include_router(host_routes.router, prefix="/api/v1")
        app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
        request = SimpleNamespace(app=app)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as http:
                async def update(raw: Dict[str, Any], answer: str) -> None:
                    row = SimpleNamespace(item_id=ITEM)
                    held = await asyncio.to_thread(catalog_cplug_gates.held_before_update, request, row)
                    await catalog_cplug_gates.stop_before_update(request, row)
                    lay(state, raw, answer)
                    await asyncio.to_thread(catalog_cplug_gates.strip_grant_after_update, request, row, held)

                async def put(sheet: Dict[str, Any], ticks: List[str]) -> httpx.Response:
                    rev = (await http.get(BASE)).json()["revision"]
                    names = [p["name"] for p in sheet["permissions"]]
                    consent = {"digest": sheet["digest"], "body_sha": sheet["body_sha"], "grants_sha": sheet["grants_sha"], "ticks": ticks}
                    return await http.put(BASE, json={"revision": rev, "enabled": True, "grants": {"app": names}, "consent": consent})

                async def sheet() -> Dict[str, Any]:
                    return (await http.get(f"{BASE}/sheet")).json()

                v1_sheet = await sheet()
                ticked = [p["name"] for p in v1_sheet["permissions"] if p["needs_tick"]]
                assert ticked
                assert (await put(v1_sheet, ticked)).status_code == 200
                assert "update_kind" not in v1_sheet
                await body(SimpleNamespace(http=http, update=update, put=put, sheet=sheet, started=started, rt=rt, state=state))
        finally:
            await rt.supervisor.shutdown()

    try:
        asyncio.run(asyncio.wait_for(go(), 60))
    finally:
        sidecar_registry.install(None)
        registry_store._cache.clear()


def test_code_only_update_is_one_short_confirm_bound_to_the_new_code(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0"), "v2")
        row = (await w.http.get(BASE)).json()
        assert row["state"] == "needs_approval" and row["grants"]["app"] == [] and row["update"]["update_kind"] == "code_only"
        shown = await w.sheet()
        assert shown["update_kind"] == "code_only" and (shown["from_version"], shown["to_version"]) == ("1.0.0", "2.0.0")
        assert all(not v for v in shown["dropped"].values())
        w.started.clear()
        done = await w.put(shown, [])
        assert done.status_code == 200, done.text
        after = done.json()
        assert after["state"] == "active" and sorted(after["grants"]["app"]) == sorted(["notify", f"network_hosts:{HOST}"])
        stored = owner_state.get(w.state, sidecar_registry.find(NAME).manifest)
        assert stored.digest == shown["digest"] and stored.prior_consent is None and after["update"] is None
        assert [s.code_digest for s in w.started] == [shown["digest"]]
        assert "update_kind" not in await w.sheet()

    scenario(tmp_path, monkeypatch, body)


def test_stale_echo_after_another_code_change_is_refused(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0"), "v2")
        card = await w.sheet()
        await w.update(manifest("3.0.0"), "v3")
        stale = await w.put(card, [])
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "consent_stale", stale.text
        now = await w.sheet()
        assert now["update_kind"] == "code_only" and (now["from_version"], now["to_version"]) == ("1.0.0", "3.0.0")
        assert (await w.put(now, [])).status_code == 200

    scenario(tmp_path, monkeypatch, body)


def test_wider_set_falls_back_to_the_full_sheet(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0", write=["notify", "sessions.message"]), "v2")
        shown = await w.sheet()
        assert shown["update_kind"] == "full"
        refused = await w.put(shown, [])
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "tick_missing", refused.text
        assert (await w.put(shown, ["sessions.message", f"network_hosts:{HOST}"])).status_code == 200

    scenario(tmp_path, monkeypatch, body)


def test_changed_host_falls_back_to_the_full_sheet(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0", methods=["GET", "POST"]), "v2")
        shown = await w.sheet()
        assert shown["update_kind"] == "full"
        assert (await w.put(shown, [])).json()["detail"]["code"] == "tick_missing"

    scenario(tmp_path, monkeypatch, body)


def test_confirm_never_grants_what_the_owner_did_not_hold(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        rev = (await w.http.get(BASE)).json()["revision"]
        assert (await w.http.put(BASE, json={"revision": rev, "grants": {"app": ["notify"]}})).status_code == 200
        await w.update(manifest("2.0.0"), "v2")
        shown = await w.sheet()
        assert shown["update_kind"] == "full"
        refused = await w.put(shown, [])
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "tick_missing", refused.text

    scenario(tmp_path, monkeypatch, body)


def test_shrink_is_code_only_and_names_what_was_dropped(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0", hosts=[]), "v2")
        shown = await w.sheet()
        assert shown["update_kind"] == "code_only"
        assert shown["dropped"]["permissions"] == [f"network_hosts:{HOST}"] and shown["dropped"]["hosts"] == [HOST]
        done = await w.put(shown, [])
        assert done.status_code == 200 and done.json()["grants"]["app"] == ["notify"], done.text

    scenario(tmp_path, monkeypatch, body)


BARE = json.loads(json.dumps(dev_lease.extract_baseline(SimpleNamespace()).as_wire()))


def held(**over: Any) -> HeldSet:
    base = dict(version="1", digest="a", permissions=("notify",), ui_slots=("panel",), hosts=('{"host": "x"}',),
                secrets={"token": ("x",)}, tier="catalog", trust_tier="warez_verified", item_id=ITEM, trust="", capabilities=BARE,
                install_uuid="a" * 32, publisher_key_id="K")
    return HeldSet(**{**base, **over})


def test_secret_host_set_tier_trust_and_slots_are_part_of_the_set():
    same = held(version="2", digest="b")
    assert update_consent.compare(held(), same)[0] is True
    assert update_consent.compare(held(), held(secrets={"token": ("x", "y")}))[0] is False
    assert update_consent.compare(held(), held(secrets={"token": ("x",), "other": ("x",)}))[0] is False
    assert update_consent.compare(held(), held(tier="unverified_github"))[0] is False
    assert update_consent.compare(held(), held(trust="unrestricted"))[0] is False
    assert update_consent.compare(held(), held(ui_slots=("panel", "rail")))[0] is False
    ok, dropped = update_consent.compare(held(), held(secrets={}, ui_slots=()))
    assert ok is True and dropped["secrets"] == ("token",) and dropped["ui_slots"] == ("panel",)
    assert HeldSet.from_wire(held().as_wire()) == held()
    assert HeldSet.from_wire({"digest": ""}) is None and HeldSet.from_wire("junk") is None
    assert HeldSet.from_wire({**held().as_wire(), "capabilities": {}}) is None
    assert HeldSet.from_wire({**held().as_wire(), "install_uuid": ""}) is None
    assert update_consent.compare(held(), held(capabilities={**BARE, "tier0": True}))[0] is True
    assert update_consent.compare(held(capabilities={**BARE, "tier0": True}), held())[0] is False


def test_strip_consent_after_an_update_drops_the_short_confirm(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0"), "v2")
        assert owner_state.strip_consent(w.state, NAME) is True
        assert owner_state.get(w.state, sidecar_registry.find(NAME).manifest).prior_consent is None
        shown = await w.sheet()
        assert "update_kind" not in shown
        refused = await w.put(shown, [])
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "tick_missing", refused.text

    scenario(tmp_path, monkeypatch, body)


AI_PERMISSION = "ai_features:cplug.clock.summary"


def with_ai(raw: Dict[str, Any], calls: int) -> Dict[str, Any]:
    return {**raw, "permissions": {**raw["permissions"], "app": [AI_PERMISSION],
                                   "reasons": {**raw["permissions"]["reasons"], AI_PERMISSION: "summaries"}},
            "ai_features": {"summary": {"capability": "chat", "calls_per_day": calls, "tokens_per_day": 1000}}}


async def assert_full(w: Any, refusal: str = "tick_missing") -> None:
    shown = await w.sheet()
    assert shown["update_kind"] == "full", shown
    refused = await w.put(shown, [])
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == refusal, refused.text


def test_a_new_mcp_tool_is_not_code_only(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        raw = manifest("2.0.0")
        raw["mcp"]["tools"] = [TOOL, {"name": "clock_zone", "description": "Zone.", "gate": "read", "inputSchema": {"type": "object"}}]
        await w.update(raw, "v2")
        await assert_full(w)

    scenario(tmp_path, monkeypatch, body)


def test_a_bigger_ai_budget_is_not_code_only(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(with_ai(manifest("2.0.0"), 100), "v2")
        await assert_full(w)

    scenario(tmp_path, monkeypatch, body, first=with_ai(manifest("1.0.0"), 50))


def test_a_no_code_plugin_gaining_a_process_is_not_code_only(tmp_path, monkeypatch):
    def no_code(version: str) -> Dict[str, Any]:
        raw = manifest(version)
        raw.pop("run")
        raw["mcp"] = {"tools": []}
        return raw

    async def body(w: Any) -> None:
        raw = manifest("2.0.0")
        raw["mcp"] = {"tools": []}
        await w.update(raw, "v2")
        await assert_full(w)

    scenario(tmp_path, monkeypatch, body, first=no_code("1.0.0"))


def test_trust_tier_and_item_id_from_real_definitions_are_part_of_the_set():
    verified = identity.trust_metadata(SimpleNamespace(item_id="acme/clock", manifest=SimpleNamespace(tier="catalog")))["trust_tier"]
    github = identity.trust_metadata(SimpleNamespace(item_id="github/clock", manifest=SimpleNamespace(tier="unverified_github")))["trust_tier"]
    assert (verified, github) == ("warez_verified", "unverified_github")
    assert update_consent.compare(held(trust_tier=verified), held(trust_tier=github))[0] is False
    assert update_consent.compare(held(item_id="acme/clock"), held(item_id="other/clock"))[0] is False
    assert update_consent.compare(held(), held(version="2", digest="b"))[0] is True


def test_uninstall_while_a_confirm_is_pending_then_reinstall_gets_the_full_sheet(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0"), "v2")
        assert identity.mark_removed(w.state, NAME, version="2.0.0", publisher_key_id="", removed_at="2026-11-30T00:00:00Z")
        identity.register_install(w.state, NAME, ITEM, {d.id for d in runtime.definitions()})
        w.rt.load_registry()
        assert owner_state.get(w.state, sidecar_registry.find(NAME).manifest).prior_consent is None
        assert "update_kind" not in await w.sheet()
        refused = await w.put(await w.sheet(), [])
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "tick_missing", refused.text

    scenario(tmp_path, monkeypatch, body)


def test_a_different_signer_never_gets_the_short_confirm(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0"), "v2")
        assert (await w.sheet())["update_kind"] == "code_only"
        w.rt._ledger_rows = lambda: [SimpleNamespace(item_id=ITEM, kind="cplug", source_index_url="https://i.example/v1", publisher_key_id="K2")]
        w.rt.load_registry()
        assert "update_kind" not in await w.sheet()
        refused = await w.put(await w.sheet(), [])
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "tick_missing", refused.text

    scenario(tmp_path, monkeypatch, body)


def test_the_remembered_set_is_bound_to_the_install_id(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0"), "v2")
        d = sidecar_registry.find(NAME)
        st = owner_state.get(w.state, d.manifest)
        assert update_consent.pending_update(d, st) is not None
        other = dataclasses.replace(d, install_key="0" * 32)
        assert update_consent.pending_update(other, st) is None
        assert update_consent.tick_baseline(other, st) == ((), ())

    scenario(tmp_path, monkeypatch, body)


def test_every_reader_of_a_stored_entry_knows_every_state_field():
    from src.plugins.host import renamed_entry, sideload  # noqa: PLC0415

    assert "prior_consent" in owner_state.STATE_FIELDS
    assert set(owner_state.STATE_FIELDS) <= set(renamed_entry._STATE_FIELDS)
    assert set(owner_state.STATE_FIELDS) <= set(sideload._STATE_FIELDS)


def test_a_downgrade_says_changed_not_updated(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(manifest("2.0.0"), "v2")
        assert (await w.sheet())["direction"] == "update"
        assert (await w.put(await w.sheet(), [])).status_code == 200
        await w.update(manifest("1.0.0"), "v1-patched")
        shown = await w.sheet()
        assert (shown["update_kind"], shown["direction"], shown["from_version"], shown["to_version"]) == ("code_only", "downgrade", "2.0.0", "1.0.0")
        assert (await w.put(shown, [])).status_code == 200
        await w.update(manifest("1.0.0"), "v1-again")
        assert (await w.sheet())["direction"] == "change"

    scenario(tmp_path, monkeypatch, body)


AUTH = {"secret": "token", "header": "Authorization", "scheme": "Bearer"}


def with_net(raw: Dict[str, Any], *, paths: List[str] = ("/v1",), auth: Optional[Dict[str, str]] = None, lan: List[str] = ()) -> Dict[str, Any]:
    host = {"host": HOST, "reason": "time source", "methods": ["GET"], "paths": list(paths)}
    perms = {**raw["permissions"], "network": [{**host, "auth": auth} if auth else host]}
    if auth:
        perms["secrets"] = [{"key": "token", "label": "Token"}]
    if lan:
        perms["lan"] = list(lan)
    return {**raw, "permissions": perms}


def with_slot(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {**raw, "ui": {"contribute": {"terminal.toolbar": [{"id": "now", "label": "Now"}]}}}


def test_a_slot_added_is_not_code_only(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(with_slot(manifest("2.0.0")), "v2")
        await assert_full(w, "consent_mismatch")

    scenario(tmp_path, monkeypatch, body)


def test_a_changed_secret_auth_is_not_code_only(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(with_net(manifest("2.0.0"), auth={**AUTH, "header": "X-Token"}), "v2")
        await assert_full(w)

    scenario(tmp_path, monkeypatch, body, first=with_net(manifest("1.0.0"), auth=AUTH))


def test_the_same_secret_and_auth_is_code_only(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(with_net(manifest("2.0.0"), auth=AUTH), "v2")
        assert (await w.sheet())["update_kind"] == "code_only"

    scenario(tmp_path, monkeypatch, body, first=with_net(manifest("1.0.0"), auth=AUTH))


def test_a_wider_path_is_not_code_only(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(with_net(manifest("2.0.0"), paths=["/"]), "v2")
        await assert_full(w)

    scenario(tmp_path, monkeypatch, body, first=with_net(manifest("1.0.0")))


def test_a_lan_entry_added_is_not_code_only(tmp_path, monkeypatch):
    async def body(w: Any) -> None:
        await w.update(with_net(manifest("2.0.0"), lan=["http://192.168.1.20:8080"]), "v2")
        await assert_full(w)

    scenario(tmp_path, monkeypatch, body, first=with_net(manifest("1.0.0")))
