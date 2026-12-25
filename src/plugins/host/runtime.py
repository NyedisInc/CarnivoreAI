
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Tuple

import structlog
from fastapi import HTTPException, Request

from src.plugins.host import activity_log, activity_reader, ai_budget, audit, capabilities, risk, egress_log, fetch_proxy, plugin_ai, secret_store, session_actions, state as owner_state, system_lifecycle
from src.plugins.host import default_roots, identity, purge_guard, renamed, sidecar_registry, sidecar_spec
from src.plugins.host.sidecar_registry import SidecarDefinition
from src.plugins.host.legacy_move import move_legacy_state
from src.plugins.sdk.ai_features import feature_id, permission_name
from src.plugins.sdk.context import CplugContext
from src.plugins.sdk.definition import GATES, CplugDefinition
from src.plugins.sdk.manifest import TIERS
from src.core.deepsearch import fallback_hook
from src.plugins.sdk import settings_aliases
from src.plugins.sdk.routing import router_prefix
from src.plugins.runtime import sandbox
from src.plugins.sdk.storage import CoreStorageSpec, CplugSchemaError, CplugStorage
from src.plugins.host import developer_mode, run_capability
from src.core.catalog import first_party_listing

logger = structlog.get_logger()

CPLUGS_TOPIC = "cplugs"
HOOK_TIMEOUT_S = 5.0
_UNAUDITED = frozenset({"work"})
_UNGATED = frozenset({"alert_resolve"})
_AUDIT_PERMISSION: Dict[str, Any] = {
    "projects": "sessions.read", "activity": "activity.read",
    "swarm": "swarm", "work": "work", "runs": "sessions.run_hidden", "toast": "notify", "toast_dismiss": "notify", "alert": "notify", "alert_resolve": "notify", "ai": "ai_features",
    "http": "network_hosts",
}

_definitions: Optional[Tuple[CplugDefinition, ...]] = None
_host: Optional["Host"] = None


class RegistryError(Exception):
    pass


def check_definitions(defs: Tuple[CplugDefinition, ...]) -> None:
    seen: Dict[str, CplugDefinition] = {}
    legacy_owner: Dict[str, str] = {}
    legacy_field: Dict[str, str] = {}
    tool_owner: Dict[str, str] = {}
    for d in defs:
        m = d.manifest
        if m.id in seen:
            raise RegistryError(f"two plugins use the id {m.id}")
        seen[m.id] = d
        for tool in m.surfaces.mcp_tools:
            if tool in tool_owner:
                raise RegistryError(f"{m.id}: tool {tool} is already declared by {tool_owner[tool]}")
            tool_owner[tool] = m.id
        for old in m.mcp_tool_aliases:
            if old in tool_owner:
                raise RegistryError(f"{m.id}: retired tool name {old} is already declared by {tool_owner[old]}")
            tool_owner[old] = m.id
        for old in m.legacy_ids:
            if old in legacy_owner:
                raise RegistryError(f"{m.id}: retired plugin id {old} is already used")
            legacy_owner[old] = m.id
        if m.renamed_from:
            if m.renamed_from in legacy_owner:
                raise RegistryError(f"{m.id}: renamed_from {m.renamed_from} is already used")
            try:
                renamed.check_reserved(m.id, m.renamed_from)
            except renamed.RenamedFromRefused as exc:
                raise RegistryError(str(exc)) from exc
            legacy_owner[m.renamed_from] = m.id
            legacy_field[m.renamed_from] = "renamed_from"
        s = m.surfaces
        if s.feed:
            raise RegistryError(f"{m.id}: feed plugins arrive with docs/cplugs.md section 8 slice 4")
        if d.parked:
            continue
        if bool(d.router) != s.routes:
            raise RegistryError(f"{m.id}: surfaces.routes is {s.routes} but the definition {'has' if d.router else 'has no'} router")
        if d.router is not None and d.router.prefix != router_prefix(m.id, third_party=m.tier not in TIERS):
            raise RegistryError(f"{m.id}: the router must come from cplug_router('{m.id}') with the layout the host picks for tier {m.tier}")
        if set(d.tools) != set(s.mcp_tools):
            raise RegistryError(f"{m.id}: tools {sorted(d.tools)} differ from surfaces.mcp_tools {sorted(s.mcp_tools)}")
        for name, spec in d.tools.items():
            if spec.gate not in GATES:
                raise RegistryError(f"{m.id}: tool {name} gate {spec.gate!r} is not one of {GATES}")
        if bool(d.storage) != s.storage:
            raise RegistryError(f"{m.id}: surfaces.storage is {s.storage} but the definition {'has' if d.storage else 'has no'} storage")
    for old, owner in legacy_owner.items():
        if old in seen:
            what = "renamed_from" if legacy_field.get(old) == "renamed_from" else "retired plugin id"
            raise RegistryError(f"{owner}: {what} {old} is also a shipped plugin")
    old_ids = renamed.old_ids(defs)
    for d in defs:
        unknown = [r for r in d.manifest.requires if r not in seen and r not in old_ids]
        if unknown:
            raise RegistryError(f"{d.id}: requires {unknown}, which this build does not ship")


def definitions() -> Tuple[CplugDefinition, ...]:
    global _definitions
    if _definitions is None:
        from src.plugins.registry import CPLUGS  # noqa: PLC0415

        check_definitions(tuple(CPLUGS))
        plugin_ai.register_features(CPLUGS)
        _definitions = renamed.resolve_requires(CPLUGS)
    return _definitions


_on_loaded: List[Callable[[CplugDefinition], None]] = []


def on_loaded(listener: Callable[[CplugDefinition], None]) -> None:
    _on_loaded.append(listener)


async def load(cplug_id: str) -> Optional[Any]:
    global _definitions
    found = find(cplug_id)
    if not isinstance(found, CplugDefinition) or not found.parked:
        return found
    from src.plugins.registry import load_plugin  # noqa: PLC0415

    fresh = await asyncio.to_thread(load_plugin, cplug_id)
    if not find(cplug_id).parked:
        return find(cplug_id)
    swapped = renamed.resolve_requires(tuple(fresh if d.id == cplug_id else d for d in definitions()))
    check_definitions(swapped)
    _definitions = swapped
    loaded = find(cplug_id)
    for listener in _on_loaded:
        listener(loaded)
    logger.info("cplug_loaded", cplug=cplug_id)
    return loaded


def hidden(d: CplugDefinition) -> bool:
    return d.manifest.tier == "dev" and not developer_mode.is_on()


def listed() -> Tuple[Any, ...]:
    return tuple(d for d in definitions() if not hidden(d)) + sidecar_registry.listed()


def find(cplug_id: str) -> Optional[Any]:
    return next((d for d in definitions() if d.id == cplug_id), None) or sidecar_registry.find(cplug_id)


def canonical_id(cplug_id: str) -> str:
    return renamed.canonical(definitions(), cplug_id)


def renamed_ids() -> FrozenSet[str]:
    return renamed.old_ids(definitions())


def reserved_plugin_ids() -> FrozenSet[str]:
    return frozenset(d.id for d in definitions()) | renamed_ids()


def legacy_target(cplug_id: str) -> Optional[CplugDefinition]:
    return next((d for d in definitions() if cplug_id in d.manifest.legacy_ids), None)


def topic_families() -> Tuple[str, ...]:
    return (CPLUGS_TOPIC,) + tuple(f"cplug.{d.id}.{n}" for d in definitions() for n in d.manifest.surfaces.topics)


def settings_defaults(schema: Mapping[str, Any]) -> Dict[str, Any]:
    fields = schema.get("fields") if isinstance(schema, Mapping) else None
    if not isinstance(fields, Mapping):
        return {}
    return {k: f.get("default") for k, f in fields.items() if isinstance(f, Mapping)}


_RATE = fetch_proxy.RateLimiter()


def _publish(topic: str) -> None:
    from src.core import resource_push  # noqa: PLC0415

    resource_push.notify(topic)


def _publish_coalesced(topic: str, key: str, min_interval: float, detail: Optional[str] = None) -> None:
    from src.core import resource_push  # noqa: PLC0415

    resource_push.notify_coalesced(topic, key, min_interval, detail)


def _push_frame(frame: Dict[str, Any]) -> bool:
    from src.core import resource_push  # noqa: PLC0415

    return resource_push.publish_frame(frame)


def _follow_family(family: str, listener: Callable[[List[str]], None]) -> Callable[[], None]:
    from src.core import resource_push  # noqa: PLC0415

    return resource_push.add_family_listener(family, listener)


def install_key_for(state_dir: Path, cplug_id: str) -> str:
    compiled = any(d.id == cplug_id for d in definitions())
    return secret_store.network_key(cplug_id, None if compiled else state_dir)


class Host:

    def __init__(self, state_dir: Path, app: Any = None, publish: Callable[[str], None] = _publish,
                 publish_coalesced: Callable[..., None] = _publish_coalesced) -> None:
        self.state_dir = Path(state_dir)
        self.app = app
        self.publish = publish
        self.publish_coalesced = publish_coalesced
        self.unavailable: Dict[str, str] = {}
        self._started: set = set()
        self.ai_gateway: Optional[Callable[[], Any]] = None

    def listed(self) -> Tuple[Any, ...]:
        return listed()

    def state(self, cplug_id: str) -> owner_state.CplugState:
        d = find(cplug_id)
        if d is None:
            raise KeyError(cplug_id)
        return owner_state.get(self.state_dir, d.manifest)

    def enabled(self, cplug_id: str) -> bool:
        d = find(cplug_id)
        return d is not None and owner_state.get(self.state_dir, d.manifest).enabled

    def granted(self, cplug_id: str, permission: str) -> bool:
        d = find(cplug_id)
        return d is not None and permission in self._live_grants(d.manifest)

    def folder(self, cplug_id: str) -> Path:
        d = find(cplug_id)
        if isinstance(d, SidecarDefinition):
            return d.folder
        if d is None:
            record = identity.lookup(self.state_dir, cplug_id)
            if record is not None:
                return identity.data_dir(self.state_dir, record.uuid)
        return self.state_dir / owner_state.STATE_DIR_NAME / cplug_id

    def sidecar_runtime(self) -> Optional[Any]:
        return getattr(getattr(self.app, "state", None), "sidecar_runtime", None)

    def install_key(self, cplug_id: str) -> str:
        return install_key_for(self.state_dir, cplug_id)

    def storage(self, cplug_id: str) -> CplugStorage:
        d = find(cplug_id)
        if d is not None and isinstance(d.storage, CoreStorageSpec):
            storage = d.storage.bind(self.folder(cplug_id), self.state_dir)
        else:
            storage = CplugStorage(self.folder(cplug_id), d.storage if d else None, self.state_dir)
        renamed_from = d.manifest.renamed_from if isinstance(d, CplugDefinition) else ""
        storage.previous_path = purge_guard.previous(self.folder(cplug_id), renamed_from)
        return storage

    def notify(self, cplug_id: str, name: str, key: Optional[str] = None) -> None:
        family = self.family(cplug_id, name)
        self.publish(family if key is None else f"{family}:{key}")

    @staticmethod
    def family(cplug_id: str, name: str) -> str:
        d = find(cplug_id)
        if d is None or name not in d.manifest.surfaces.topics:
            raise ValueError(f"plugin {cplug_id} declares no topic {name}")
        return f"cplug.{cplug_id}.{name}"

    def push_data(self, cplug_id: str, name: str, data: Dict[str, Any]) -> bool:
        from src.models.websocket import WSMessageType  # noqa: PLC0415

        return _push_frame({"type": WSMessageType.CPLUG_DATA.value, "topic": self.family(cplug_id, name), "data": data})

    def follow(self, cplug_id: str, name: str, listener: Callable[[List[str]], None]) -> Callable[[], None]:
        return _follow_family(self.family(cplug_id, name), listener)

    def _live_grants(self, manifest: Any) -> FrozenSet[str]:
        st = owner_state.get(self.state_dir, manifest)
        return self._effective_grants(manifest, st) if st.enabled else frozenset()

    def _grants_now(self, manifest: Any) -> FrozenSet[str]:
        return self._effective_grants(manifest, owner_state.get(self.state_dir, manifest))

    @staticmethod
    def _effective_grants(manifest: Any, st: owner_state.CplugState) -> FrozenSet[str]:
        if risk.consent_owed(manifest.tier, manifest.code_digest, st.digest):
            return frozenset()
        return frozenset(st.grants)

    def context(self, cplug_id: str, *, request: Optional[Request] = None,
                infos: Optional[capabilities.Infos] = None, app_state: Any = None, background: bool = False,
                at_boot: bool = False) -> CplugContext:
        d = find(cplug_id)
        if d is None:
            raise KeyError(cplug_id)
        st = owner_state.get(self.state_dir, d.manifest)
        live = lambda: self._grants_now(d.manifest)  # noqa: E731
        grants = live()
        outside = risk.needs_consent(d.manifest.tier)
        if request is not None:
            app_state = request.app.state
        elif app_state is None:
            app_state = getattr(self.app, "state", None)
        if background and request is None and self.app is not None:
            request = session_actions.AppRequest(self.app)
        caps: Dict[str, Any] = {}
        reader = infos or capabilities.local_infos_from_app(app_state)
        if "sessions.read" in grants:
            if outside:
                caps["sessions"] = capabilities.RestrictedSessions(
                    reader, request, "sessions.message" in grants, may_control="sessions.control" in grants)
            else:
                caps["sessions"] = capabilities.Sessions(reader, request, "sessions.message" in grants,
                                                         may_resume="sessions.create" in grants, app_state=app_state)
            caps["projects"] = capabilities.Projects(restricted=outside)
        if "activity.read" in grants:
            caps["activity"] = activity_reader.ActivityReader(self.state_dir)
        if "swarm" in grants:
            caps["swarm"] = capabilities.swarm_capability(self.state_dir, reader, app_state)
        if "work" in grants:
            caps["work"] = capabilities.work_capability(self.state_dir)
        if "sessions.run_hidden" in grants:
            caps["runs"] = run_capability.Runs(cplug_id, app_state)
        if "notify" in grants:
            caps["toast"] = (capabilities.toaster(cplug_id, app_state, f"{cplug_id}: ") if outside
                             else capabilities.toaster(cplug_id, app_state))
            caps["toast_dismiss"] = capabilities.toast_dismisser(cplug_id, app_state)
            caps["alert"] = capabilities.alerter(cplug_id, outside)
        if "notify" in d.manifest.permissions:
            caps["alert_resolve"] = capabilities.alert_resolver(cplug_id, outside)
        granted_ai = {feature_id(d.id, n): f for n, f in d.manifest.ai_features.items()
                      if permission_name(d.id, n) in grants}
        if granted_ai:
            caps["ai"] = plugin_ai.PluginAi(cplug_id, granted_ai, ai_budget.AiBudget(self.state_dir), self.ai_gateway)
        net = d.manifest.network
        key = self.install_key(cplug_id)
        if any(e.permission in grants for e in (*net.network_hosts, *net.lan_hosts)):
            caps["http"] = fetch_proxy.PluginFetch(d.manifest, key,
                                                   lambda: self._live_grants(d.manifest), secret_store.SecretStore(self.state_dir),
                                                   egress_log.EgressLog(self.state_dir), _RATE)
        log = activity_log.ActivityLog(self.state_dir)
        permissions = {**_AUDIT_PERMISSION, "sessions": audit.sessions_permission_for(outside)}
        caps = {name: cap if name in _UNAUDITED else audit.audited(cap, log, key, name, permissions[name], None if name in _UNGATED else live)
                for name, cap in caps.items()}
        defaults = settings_defaults(d.manifest.settings_schema)
        aliases = d.manifest.settings_aliases
        settings_aliases.declare(aliases)
        settings = settings_aliases.merged(defaults, st.settings, aliases)
        return CplugContext(cplug_id, storage=self.storage(cplug_id), settings=settings,
                            settings_source=lambda: settings_aliases.merged(defaults, owner_state.get(self.state_dir, d.manifest).settings, aliases),
                            settings_adopter=lambda source_id, keys: self.adopt_settings(d, source_id, keys),
                            enabled_source=lambda: self.enabled(cplug_id),
                            notify=lambda name, key=None: self.notify(cplug_id, name, key),
                            push=lambda name, data: self.push_data(cplug_id, name, data),
                            follow=lambda name, listener: self.follow(cplug_id, name, listener),
                            log=structlog.get_logger().bind(cplug=cplug_id), grants=grants, capabilities=caps, at_boot=at_boot,
                            grants_source=live)

    def adopt_settings(self, d: CplugDefinition, source_id: str, keys: Tuple[str, ...]) -> Dict[str, Any]:
        source = find(source_id)
        if source is None or source_id not in d.manifest.requires:
            raise ValueError(f"{d.id} may adopt settings only from a plugin it requires, not {source_id!r}")
        saved = owner_state.get(self.state_dir, source.manifest).settings
        moved: Dict[str, Any] = {}

        def mutate(st: owner_state.CplugState) -> owner_state.CplugState:
            moved.clear()
            moved.update({k: saved[k] for k in keys if k in saved and k not in st.settings})
            return replace(st, settings={**st.settings, **moved})

        if any(k in saved and k not in owner_state.get(self.state_dir, d.manifest).settings for k in keys):
            owner_state.update(self.state_dir, d.manifest, None, mutate)
        return dict(moved)

    async def _with_code(self, d: CplugDefinition) -> Optional[CplugDefinition]:
        try:
            return await load(d.id)
        except Exception as exc:  # noqa: BLE001
            logger.error("cplug_load_failed", cplug=d.id, error_type=type(exc).__name__, error=str(exc)[:300], exc_info=True)
            self.unavailable[d.id] = f"could not be loaded: {type(exc).__name__}"
            return None

    async def _hook(self, d: CplugDefinition, which: str, *, at_boot: bool = False) -> None:
        system = system_lifecycle.HOOKS.get(d.id)
        if which == "start":
            default_roots.fill(self.state_dir, d.manifest, d.filled_roots)
        hook = {"start": d.on_start, "stop": d.on_stop, "settings": d.on_settings}[which]
        app_hook = {"start": d.on_app_start, "stop": d.on_app_stop}.get(which) if self.app is not None else None
        if hook is None and app_hook is None and (system is None or which == "settings"):
            return
        ctx = self.context(d.id, background=which != "stop", at_boot=at_boot) if (hook is not None or app_hook is not None) else None
        try:
            if app_hook is not None:
                await asyncio.wait_for(app_hook(self.app, ctx), timeout=HOOK_TIMEOUT_S)
            if hook is not None or app_hook is None:
                call = hook(ctx) if hook is not None else system[0 if which == "start" else 1](self.app)
                await asyncio.wait_for(call, timeout=HOOK_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001
            logger.error("cplug_hook_failed", cplug=d.id, hook=which, error_type=type(exc).__name__, error=str(exc)[:300], exc_info=True)
            if which == "start":
                reason = f": {str(exc)[:200]}" if isinstance(exc, CplugSchemaError) else ""
                self.unavailable[d.id] = f"start hook failed: {type(exc).__name__}{reason}"

    async def start(self) -> None:
        for d in definitions():
            if d.parked and self.enabled(d.id):
                await self._with_code(d)
        pending = [d for d in definitions() if not d.parked and self.enabled(d.id) and d.id not in self._started]
        pending_ids = {d.id for d in pending}
        completed: set = set(self._started)
        try:
            while pending:
                ready = [
                    d for d in pending
                    if all((req not in pending_ids) or (req in completed) for req in d.manifest.requires)
                ]
                if not ready:
                    ready = [pending[0]]
                ready_ids = {d.id for d in ready}
                pending = [d for d in pending if d.id not in ready_ids]
                for d in ready:
                    self._started.add(d.id)
                if len(ready) == 1:
                    await self._hook(ready[0], "start", at_boot=True)
                else:
                    await asyncio.gather(*(self._hook(d, "start", at_boot=True) for d in ready))
                completed.update(ready_ids)
        finally:
            fallback_hook.end_boot()
        from src.plugins.host import plugin_channels  # noqa: PLC0415

        plugin_channels.sync_all(self, self.listed())
        logger.info("cplug_host_started", cplugs=[d.id for d in definitions()], enabled=sorted(self._started))

    async def stop(self) -> None:
        from src.plugins.host import plugin_channels  # noqa: PLC0415

        for d in definitions():
            if d.id in self._started:
                self._started.discard(d.id)
                await self._hook(d, "stop")
            plugin_channels.unregister_plugin(d.id, host=self, publish=False)

    async def switched(self, cplug_id: str, enabled: bool) -> None:
        from src.plugins.host import plugin_channels, ui_slots  # noqa: PLC0415

        d = find(cplug_id)
        if isinstance(d, SidecarDefinition):
            await self._switch_sidecar(d, enabled)
            return
        if d is None:
            return
        has_sidecar_tab = bool(getattr(d.manifest, "page", None) or (isinstance(getattr(d.manifest, "ui_meta", None), Mapping) and d.manifest.ui_meta.get("sidebar_tab")))
        if d.manifest.surfaces.tabs or has_sidecar_tab:
            self.publish("browser_pages")
        if enabled and cplug_id not in self._started:
            self.unavailable.pop(cplug_id, None)
            loaded = await self._with_code(d)
            if loaded is not None:
                d = loaded
            if loaded is not None and self.enabled(cplug_id) and cplug_id not in self._started:
                self._started.add(cplug_id)
                await self._hook(d, "start")
        elif not enabled and cplug_id in self._started:
            self._started.discard(cplug_id)
            await self._hook(d, "stop")
        live = self.sidecar_runtime()
        safe_active = any(live.safe_mode().values()) if live is not None and hasattr(live, "safe_mode") else False
        sup = getattr(live, "supervisor", None) if live is not None else None
        plugin_channels.sync_plugin(
            self,
            d,
            safe_mode_active=safe_active,
            supervisor=sup,
            tier0_registry=getattr(live, "tier0_channels", None) if live is not None else None,
        )
        defs = live._all_definitions() if live is not None and hasattr(live, "_all_definitions") else listed()
        ui_slots.registry_for(self.state_dir).sync(
            defs,
            host=self,
            safe_mode_active=safe_active,
            supervisor=sup,
        )

    async def follow_switches(self) -> None:
        for d in definitions():
            enabled = self.enabled(d.id)
            if enabled == (d.id in self._started):
                continue
            try:
                await self.switched(d.id, enabled)
            except Exception as exc:  # noqa: BLE001
                logger.error("cplug_follow_switch_failed", cplug=d.id, enabled=enabled, error_type=type(exc).__name__, error=str(exc)[:300], exc_info=True)

    async def _switch_sidecar(self, d: SidecarDefinition, enabled: bool) -> None:
        from src.plugins.host import plugin_channels, ui_slots  # noqa: PLC0415

        live = self.sidecar_runtime()
        if live is None:
            return
        if enabled:
            if getattr(d.manifest, "tier", None) == "catalog":
                await live.index.ensure()
            try:
                await live.supervisor.activate(self.sidecar_spec(d))
                await live.mcp_health_switched(d.id, not any(live.safe_mode().values()))
            except sandbox.SandboxUnavailable as exc:
                logger.warning("cplug_activate_failed", cplug=d.id, error_type=type(exc).__name__)
        else:
            await live.supervisor.disable(d.id)
            await live.mcp_health_switched(d.id, False)
            await asyncio.to_thread(live.supervisor.cancel_effects, d.id, "disabled")
            await asyncio.to_thread(live.resolve_alerts, d.id)
        plugin_channels.sync_plugin(
            self,
            d,
            safe_mode_active=any(live.safe_mode().values()),
            supervisor=live.supervisor,
            tier0_registry=live.tier0_channels,
        )
        defs = live._all_definitions() if hasattr(live, "_all_definitions") else listed()
        ui_slots.registry_for(self.state_dir).sync(
            defs,
            host=self,
            safe_mode_active=any(live.safe_mode().values()),
            supervisor=live.supervisor,
        )
        if hasattr(live, "refresh_feed"):
            live.refresh_feed()

    async def restart_sidecar(self, d: SidecarDefinition, *, stop_timeout: Optional[float] = None) -> Optional[str]:
        live = self.sidecar_runtime()
        if live is None:
            return None
        manifest = getattr(d, "manifest", None)
        if getattr(manifest, "tier", None) == "catalog":
            await live.index.ensure()
        spec = self.sidecar_spec(d)
        try:
            state = (
                await live.supervisor.restart(spec)
                if stop_timeout is None
                else await live.supervisor.restart(spec, stop_timeout=stop_timeout)
            )
        except sandbox.SandboxUnavailable as exc:
            logger.warning("cplug_activate_failed", cplug=d.id, error_type=type(exc).__name__)
            return None
        await live.mcp_health_switched(d.id, not any(live.safe_mode().values()))
        return state

    def sidecar_spec(self, d: SidecarDefinition) -> Any:
        st = owner_state.get(self.state_dir, d.manifest)
        consented = bool(st.digest) and st.digest == d.manifest.code_digest
        owed = risk.consent_owed(d.manifest.tier, d.manifest.code_digest, st.digest)
        return sidecar_spec.build_spec(d, self._effective_grants(d.manifest, st), st.settings, consented, first_party_listing.pinned_key_id() or "",
                                       consent_owed=owed)

    async def settings_saved(self, cplug_id: str) -> None:
        d = find(cplug_id)
        if d is not None and d.on_settings is not None and cplug_id in self._started:
            await self._hook(d, "settings")


def install(app: Any = None, state_dir: Optional[Path] = None) -> Host:
    global _host
    if state_dir is None:
        from src.config import settings  # noqa: PLC0415

        state_dir = Path(settings.get_state_dir())
    move_legacy_state(state_dir)
    host = Host(state_dir, app)
    if app is not None:
        app.state.cplugs_host = host
    _host = host
    return host


def current() -> Host:
    return _host if _host is not None else install()


def host_for(app: Any) -> Host:
    host = getattr(getattr(app, "state", None), "cplugs_host", None)
    return host if isinstance(host, Host) else current()


def require_enabled(cplug_id: str) -> Callable[[Request], None]:
    def dependency(request: Request) -> None:
        host = host_for(request.app)
        if not host.enabled(cplug_id):
            raise HTTPException(status_code=409, detail={"code": "cplug_disabled", "detail": f"the {cplug_id} plugin is off"})
        if cplug_id in host.unavailable:
            raise HTTPException(status_code=503, detail={"code": "cplug_unavailable", "detail": host.unavailable[cplug_id]})

    return dependency
