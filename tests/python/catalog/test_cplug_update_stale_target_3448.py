
from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.api import catalog_installed_support as support
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.skills.ledger import InstallLedger
from src.core.skills.ledger_types import InstalledItem, InstallTarget

STAMP = "2026-12-01T00:00:00Z"


class Roots:

    def __init__(self, base: Path) -> None:
        self.base = base

    def pending_dir(self) -> Path:
        (self.base / "pending").mkdir(parents=True, exist_ok=True)
        return self.base / "pending"

    def trash_dir(self, harness, scope, project_path) -> Path:
        return self.base / "trash"

    def legacy_targets_for(self, kind, scope, project_path):
        return ()


class Clock:
    def now(self) -> float:
        return 1789574400.0

    def monotonic(self) -> float:
        return 1000.0


def item() -> InstalledItem:
    return InstalledItem(
        install_id="i1", item_id="carnivore/mcphealth", kind="cplug", publisher="carnivore", name="mcphealth",
        version="1.0.0", digest="sha256:" + "a" * 64, scope="global", project_path="", auto_update=False,
        source_index_url="https://example.invalid/index.json", consented_digest=None, consented_body_sha=None,
        publisher_key_id="RWQtest", revision=1, installed_at=STAMP, updated_at=STAMP, consent_via="sheet",
    )


@pytest.fixture
def world(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    ensure_db_migrated(state, 4, "0.8.2")
    live = state / "plugins" / "mcphealth"
    live.mkdir(parents=True)
    (live / "main.py").write_text("old")
    stale = state / "cplug-code" / "mcphealth"
    with closing(connect(db_path_for(state))) as conn:
        InstallLedger(conn).insert(item(), [InstallTarget(install_id="i1", harness="claude", path=str(stale))])

    @contextmanager
    def ledger():
        with closing(connect(db_path_for(state))) as conn:
            yield InstallLedger(conn)

    services = SimpleNamespace(
        install_roots=Roots(tmp_path / "roots"),
        catalog=SimpleNamespace(ledger=ledger, open_db=lambda: connect(db_path_for(state)), index_url=lambda: "https://example.invalid/index.json"),
        clock=Clock(),
        settings_reader=SimpleNamespace(state_dir=lambda: state),
    )
    monkeypatch.setattr(support, "executable_members", lambda _a: [])
    monkeypatch.setattr(support, "mark_declined", lambda *_a: None)
    monkeypatch.setattr(support, "prune_theme_pins_with", lambda *_a: None)
    monkeypatch.setattr(support, "forget_watch_rows", lambda *_a: None)
    monkeypatch.setattr(support, "drop_theme_run_grant_with", lambda *_a: None)
    monkeypatch.setattr(support, "announce_theme_change", lambda *_a: None)
    return SimpleNamespace(state=state, live=live, stale=stale, services=services, ledger=ledger)


def test_update_swaps_the_live_plugins_folder_and_heals_the_recorded_path(world, tmp_path):
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "main.py").write_text("new")
    version = SimpleNamespace(v="2.0.0", provenance=None)
    support.apply_update_with(
        world.services, row=item(), version=version, staged=SimpleNamespace(path=staged, digest="sha256:" + "b" * 64, archive=b""),
        body_sha="x", expected_revision=1,
    )
    assert (world.live / "main.py").read_text() == "new"
    with world.ledger() as ledger:
        assert [t.path for t in ledger.targets("i1")] == [str(world.live)]


def test_uninstall_trashes_the_live_plugins_folder_not_reports_it_missing(world):
    out = support.uninstall_with(world.services, "i1")
    assert out.missing == [] and len(out.trashed) == 1
    assert not world.live.exists()
