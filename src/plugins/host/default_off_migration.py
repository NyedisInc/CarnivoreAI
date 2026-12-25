
from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping

import structlog

from src.core.db import DatastoreError
from src.plugins.host import registry_store, runtime, state as owner_state

logger = structlog.get_logger()

DECIDED_KEY = "defaults_decided"


def _decided(document: Mapping[str, Any]) -> List[str]:
    block = document.get(registry_store.MIGRATION_KEY)
    held = block.get(DECIDED_KEY) if isinstance(block, Mapping) else None
    return [i for i in held if isinstance(i, str)] if isinstance(held, list) else []


def migrate(state_dir: Path, fresh_install: bool, was_on: Mapping[str, Callable[[], bool]]) -> Dict[str, bool]:
    out: Dict[str, bool] = {}
    before = _decided(registry_store.load_document(state_dir) or {})
    answered: List[str] = []
    for feature_id, asked in was_on.items():
        definition = runtime.find(feature_id)
        if definition is None or feature_id in before:
            continue
        if owner_state.stored_enabled(state_dir, feature_id) is not None:
            answered.append(feature_id)
            continue
        try:
            on = fresh_install is not True and asked()
        except (sqlite3.Error, DatastoreError, OSError) as exc:
            logger.error("feature_default_unanswered", feature=feature_id, error=f"{type(exc).__name__}: {exc}")
            continue
        manifest = definition.manifest
        owner_state.update(state_dir, manifest, None, lambda st, on=on, m=manifest: replace(st, enabled=on, grants=tuple(m.permissions) if on else ()))
        out[feature_id] = on
        answered.append(feature_id)
    if answered:

        def record(document: Dict[str, Any]) -> None:
            document.setdefault(registry_store.MIGRATION_KEY, {})[DECIDED_KEY] = sorted({*_decided(document), *answered})

        registry_store.commit(state_dir, record, log_event="feature_defaults_record_failed")
    if out:
        logger.info("feature_defaults_stored", stored=out)
    return out
