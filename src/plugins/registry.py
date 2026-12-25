
from __future__ import annotations

import importlib
from pathlib import Path
from typing import List, Optional, Tuple

import structlog

from src.config import StateDirUnavailableError, settings
from src.core.product_identity import env_value
from src.plugins.host import state as owner_state
from src.plugins.sdk import CplugDefinition, load_manifest
from src.plugins.ship_order import ship_order

logger = structlog.get_logger()

PLUGINS_ROOT = Path(__file__).resolve().parent
TOML_FILE = "carnivore.toml"
LOAD_ALL_ENV = "PLUGINS_LOAD_ALL"


class ShipListError(Exception):
    pass


def manifest_path(folder: Path) -> Optional[Path]:
    candidate = folder / TOML_FILE
    return candidate if candidate.is_file() else None


def plugin_folders(root: Path = PLUGINS_ROOT) -> List[str]:
    found = (
        sorted(p.name for p in root.iterdir() if p.is_dir() and (p / "__init__.py").is_file() and manifest_path(p) is not None)
        if root.is_dir()
        else []
    )
    rank = {name: i for i, name in enumerate(ship_order())}
    return sorted(found, key=lambda n: (rank.get(n, len(rank)), n))


def load_all() -> bool:
    return env_value(LOAD_ALL_ENV) == "1"


def load_plugin(name: str) -> CplugDefinition:
    definition = getattr(importlib.import_module(f"src.plugins.{name}"), "CPLUG", None)
    if not isinstance(definition, CplugDefinition):
        raise ShipListError(f"src/plugins/{name} has a manifest but no CPLUG definition")
    if definition.id != name:
        raise ShipListError(f"src/plugins/{name} declares id {definition.id!r}; the folder name must be the plugin id")
    return definition


def discover(root: Path = PLUGINS_ROOT) -> Tuple[CplugDefinition, ...]:
    everything = load_all()
    if not everything:
        try:
            state_dir = settings.get_state_dir()
        except StateDirUnavailableError as exc:
            logger.warning("cplug_ship_list_no_state_dir", error=str(exc))
            everything = True
    out: List[CplugDefinition] = []
    for name in plugin_folders(root):
        if not everything:
            manifest = load_manifest(str(root / name / "__init__.py"))
            if manifest.id != name:
                raise ShipListError(f"src/plugins/{name} declares id {manifest.id!r}; the folder name must be the plugin id")
            if not owner_state.must_load(state_dir, manifest):
                out.append(CplugDefinition(manifest=manifest, parked=True))
                continue
        out.append(load_plugin(name))
    logger.info("cplug_ship_list", plugins=[d.id for d in out], not_loaded=[d.id for d in out if d.parked])
    return tuple(out)


CPLUGS: Tuple[CplugDefinition, ...] = discover()
