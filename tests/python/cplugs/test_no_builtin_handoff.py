
from __future__ import annotations

from tests.python.cplugs.sections import CPLUGS, ROOT, feature_ids


def test_the_python_registry_has_no_handoff() -> None:
    assert "handoff" not in feature_ids()
    assert not (CPLUGS / "handoff").exists()


def test_the_web_registry_has_no_handoff() -> None:
    assert not (ROOT / "web" / "src" / "plugins" / "handoff").exists()


def test_no_feature_catalog_entry_names_it() -> None:
    assert not (ROOT / "features" / "catalog" / "handoff.json").exists()
