
from __future__ import annotations

import re
from pathlib import Path

from src.core.pipeline import registry

CATALOG = Path(__file__).resolve().parents[2] / "client" / "js" / "i18n" / "catalog.en.js"
NAME_KEY = re.compile(r"'pipeline\.plugin_name\.([a-z0-9_]+)'\s*:")


def test_every_registered_plugin_has_a_catalog_name() -> None:
    named = set(NAME_KEY.findall(CATALOG.read_text(encoding="utf-8")))
    assert named, "the scan found no pipeline.plugin_name keys at all; the pattern or the catalog path is wrong"
    missing = sorted(p.id for p in registry.PLUGINS if p.id not in named)
    assert not missing, f"add pipeline.plugin_name.<id> to client/js/i18n/catalog.en.js for: {missing}"
