
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from src.plugins.host import capability_wire, consent as consent_mod, dev_lease, identity, risk
from src.plugins.host import state as owner_state
from src.plugins.host.plugin_manifest import SidecarManifest
from src.plugins.host.secret_store import SecretStore
from src.plugins.host.sidecar_registry import SidecarDefinition
from src.plugins.host.state import CplugState
from src.plugins.sdk.definition import CplugDefinition
from src.plugins.sdk.manifest import ManifestError, version_tuple

CODE_ONLY = "code_only"
FULL = "full"

UPDATE, DOWNGRADE, CHANGE = "update", "downgrade", "change"

AnyDefinition = Union[CplugDefinition, SidecarDefinition]

_STRS = ("version", "digest", "tier", "trust_tier", "item_id", "trust", "install_uuid", "publisher_key_id")
_LISTS = ("permissions", "ui_slots", "hosts")


@dataclass(frozen=True)
class HeldSet:

    version: str
    digest: str
    permissions: Tuple[str, ...] = ()
    ui_slots: Tuple[str, ...] = ()
    hosts: Tuple[str, ...] = ()
    secrets: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)
    tier: str = ""
    trust_tier: str = ""
    item_id: str = ""
    trust: str = ""
    capabilities: Mapping[str, Any] = field(default_factory=dict)
    install_uuid: str = ""
    publisher_key_id: str = ""

    def as_wire(self) -> Dict[str, Any]:
        return {**{k: getattr(self, k) for k in _STRS}, **{k: list(getattr(self, k)) for k in _LISTS},
                "secrets": {k: list(v) for k, v in self.secrets.items()}, "capabilities": json.loads(json.dumps(self.capabilities))}

    @classmethod
    def from_wire(cls, raw: object) -> Optional["HeldSet"]:
        if not isinstance(raw, Mapping):
            return None
        if not all(isinstance(raw.get(k), str) for k in _STRS) or not raw.get("digest") or not raw.get("install_uuid"):
            return None
        if not all(isinstance(raw.get(k), list) and all(isinstance(x, str) for x in raw[k]) for k in _LISTS):
            return None
        secrets = raw.get("secrets")
        if not isinstance(secrets, Mapping) or not all(
            isinstance(k, str) and isinstance(v, list) and all(isinstance(x, str) for x in v) for k, v in secrets.items()
        ):
            return None
        if capability_wire.baseline_from_wire(raw.get("capabilities")) is None:
            return None
        return cls(**{k: raw[k] for k in _STRS}, **{k: tuple(raw[k]) for k in _LISTS},
                   secrets={k: tuple(v) for k, v in secrets.items()}, capabilities=raw["capabilities"])


@dataclass(frozen=True)
class UpdateVerdict:

    kind: str
    direction: str
    from_version: str
    to_version: str
    dropped: Mapping[str, Tuple[str, ...]]
    held: HeldSet

    def as_wire(self) -> Dict[str, Any]:
        return {"update_kind": self.kind, "direction": self.direction, "from_version": self.from_version,
                "to_version": self.to_version, "dropped": {k: list(v) for k, v in self.dropped.items()}}


def direction_of(from_version: str, to_version: str) -> str:
    try:
        old, new = version_tuple(from_version), version_tuple(to_version)
    except ManifestError:
        return CHANGE
    return UPDATE if new > old else DOWNGRADE if new < old else CHANGE


def _host_entries(manifest: SidecarManifest) -> List[Tuple[str, Tuple[str, ...], str]]:
    net = manifest.network
    out: List[Tuple[str, Tuple[str, ...], str]] = []
    for h in net.network_hosts:
        auth = [h.auth.secret, h.auth.header, h.auth.scheme] if h.auth else None
        doc = {"host": h.host, "methods": sorted(h.methods), "paths": sorted(h.paths), "auth": auth}
        out.append((json.dumps(doc, sort_keys=True), (h.permission, h.write_permission), h.host))
    for h in net.lan_hosts:
        doc = {"lan": h.entry, "methods": sorted(h.methods), "paths": sorted(h.paths)}
        out.append((json.dumps(doc, sort_keys=True), (h.permission, h.write_permission), h.entry))
    return out


def _secrets(manifest: SidecarManifest) -> Dict[str, Tuple[str, ...]]:
    return {s.name: SecretStore._bindings(manifest, s.name) for s in manifest.network.secrets}


def _identity_of(definition: SidecarDefinition) -> Dict[str, str]:
    m = definition.manifest
    return {"tier": m.tier, "trust_tier": str(identity.trust_metadata(definition)["trust_tier"]), "item_id": definition.item_id,
            "trust": str(m.trust or ""), "install_uuid": definition.install_key, "publisher_key_id": definition.publisher_key_id}


def asked_set(definition: SidecarDefinition) -> HeldSet:
    m = definition.manifest
    return HeldSet(m.version, m.code_digest, tuple(m.permissions), consent_mod.declared_ui_slots(m),
                   tuple(c for c, _g, _n in _host_entries(m)), _secrets(m),
                   capabilities=dev_lease.extract_baseline(m).as_wire(), **_identity_of(definition))


def held_set(definition: SidecarDefinition, state: CplugState) -> Optional[HeldSet]:
    m = definition.manifest
    if not risk.needs_consent(m.tier) or risk.consent_owed(m.tier, m.code_digest, state.digest):
        return None
    grants = set(state.grants)
    hosts = tuple(c for c, names, _n in _host_entries(m) if grants & set(names))
    return HeldSet(m.version, m.code_digest, tuple(p for p in m.permissions if p in grants), tuple(state.ui_slot_grants), hosts,
                   _secrets(m), capabilities=dev_lease.extract_baseline(m).as_wire(), **_identity_of(definition))


def compare(held: HeldSet, asked: HeldSet) -> Tuple[bool, Dict[str, Tuple[str, ...]]]:
    same_secrets = all(name in held.secrets and tuple(held.secrets[name]) == tuple(hosts) for name, hosts in asked.secrets.items())
    code_only = (
        set(asked.permissions) <= set(held.permissions)
        and set(asked.ui_slots) <= set(held.ui_slots)
        and set(asked.hosts) <= set(held.hosts)
        and same_secrets
        and all(getattr(asked, k) == getattr(held, k) for k in ("tier", "trust_tier", "item_id", "trust"))
        and not capability_wire.widening(held.capabilities, asked.capabilities)
    )
    gone_hosts = [json.loads(c) for c in held.hosts if c not in set(asked.hosts)]
    dropped = {
        "permissions": tuple(p for p in held.permissions if p not in set(asked.permissions)),
        "ui_slots": tuple(s for s in held.ui_slots if s not in set(asked.ui_slots)),
        "hosts": tuple(str(h.get("host") or h.get("lan") or "") for h in gone_hosts),
        "secrets": tuple(s for s in held.secrets if s not in asked.secrets),
    }
    return code_only, dropped


def pending_update(definition: AnyDefinition, state: CplugState) -> Optional[UpdateVerdict]:
    if not isinstance(definition, SidecarDefinition):
        return None
    m = definition.manifest
    if not risk.needs_consent(m.tier) or not m.code_digest or not risk.consent_owed(m.tier, m.code_digest, state.digest):
        return None
    held = HeldSet.from_wire(state.prior_consent)
    if held is None or held.digest == m.code_digest:
        return None
    if (held.install_uuid, held.publisher_key_id) != (definition.install_key, definition.publisher_key_id):
        return None
    code_only, dropped = compare(held, asked_set(definition))
    return UpdateVerdict(CODE_ONLY if code_only else FULL, direction_of(held.version, m.version), held.version, m.version, dropped, held)


def row_field(definition: AnyDefinition, state: CplugState) -> Optional[Dict[str, Any]]:
    verdict = pending_update(definition, state)
    return verdict.as_wire() if verdict is not None else None


def sheet_for(state_dir: Path, definition: AnyDefinition) -> Dict[str, Any]:
    st = owner_state.get(state_dir, definition.manifest)
    return {**consent_mod.sheet(definition.manifest, st.grants, st.ui_slot_grants), **(row_field(definition, st) or {})}


def tick_baseline(definition: AnyDefinition, state: CplugState) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    verdict = pending_update(definition, state)
    if verdict is None or verdict.kind != CODE_ONLY:
        return tuple(state.grants), tuple(state.ui_slot_grants)
    m, held = definition.manifest, verdict.held
    return (tuple(p for p in m.permissions if p in set(held.permissions)),
            tuple(s for s in consent_mod.declared_ui_slots(m) if s in set(held.ui_slots)))
