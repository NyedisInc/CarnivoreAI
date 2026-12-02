
from __future__ import annotations

from types import SimpleNamespace

from src.core.live_install_roots import LiveInstallRoots
from src.core.skills.install_plan import plan_install
from src.core.skills.install_types import InstallPlan, InstallRefusal
from tests.test_skill_installer import SCOPE_GLOBAL, ledger, make_item, make_version, stage  # noqa: F401


def _plan(tmp_path, ledger):
    staged = stage(tmp_path)
    manifest = staged.path / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name": "review"}')
    version = make_version(staged.digest)
    item = make_item(version).model_copy(update={"kind": "mod"})
    return plan_install(
        item=item, version=version, staged=staged, scope=SCOPE_GLOBAL, project_path=None,
        ledger=ledger, roots=LiveInstallRoots(settings_reader=SimpleNamespace(state_dir=lambda: tmp_path / "state")), discovery_listing=(),
    )


def test_first_mod_makes_the_mods_folder_below_an_existing_claude_home(tmp_path, monkeypatch, ledger):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    plan = _plan(tmp_path, ledger)
    assert isinstance(plan, InstallPlan), plan
    assert [t.create_root_within for t in plan.targets] == [home / ".claude"]
    assert not (home / ".claude" / "mods").exists()


def test_no_claude_home_refuses_in_plain_words_and_makes_nothing(tmp_path, monkeypatch, ledger):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    refusal = _plan(tmp_path, ledger)
    assert isinstance(refusal, InstallRefusal)
    assert refusal.code == "root_absent"
    assert "claude code is not set up" in refusal.detail
    assert list(home.iterdir()) == []
