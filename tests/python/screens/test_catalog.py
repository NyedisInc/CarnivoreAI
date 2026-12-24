
import glob
import os
from pathlib import Path

import pytest

from src.core.agent_manifests import engine
from src.core.approvals import cli_trust
from src.core.approvals.auto_answer.catalog import RULE_INFOS
from src.core.approvals import extract
from src.core.approvals.extract import (
    DIALOG_SCREENS, KIND_ASK, KIND_CODEX, KIND_PERMISSION, KIND_PLAN, NON_SCREEN_KINDS, extract_dialog,
)
from src.core.attention.codex_pane import CODEX_DIALOG_TESTS, CODEX_STATE_SCREENS, classify_codex_pane
from src.core.attention.pane_markers import PANE_DIALOG_TESTS, PANE_STATE_SCREENS, classify_pane_tail
from src.core.attention.startup_undecoded import DECODABLE_KINDS
from src.core.screens import catalog as C
from src.core.session_startup_gate import (
    SCREEN_HELD_PEER_MESSAGE, SCREEN_TRUST, STARTUP_SCREEN_MARKERS, startup_screen_kind,
)

TESTS = Path(__file__).resolve().parents[2]
FIXTURES = TESTS / "fixtures"
MINE = Path(__file__).parent / "fixtures"
SCREENS = {s.id: s for s in C.all_screens()}


def read(rel: str) -> str:
    path = FIXTURES / rel if (FIXTURES / rel).exists() else MINE / rel
    return path.read_text(encoding="utf-8")


def pane(text):
    return classify_pane_tail(text.splitlines())


RECOGNIZED = {
    SCREEN_HELD_PEER_MESSAGE: ("startup_screens/held-plain-100x16.txt",
                               lambda t: extract_dialog(t, "claude").startup_kind == SCREEN_HELD_PEER_MESSAGE),
    C.SCREEN_ASK: ("approvals/claude_single.txt", lambda t: pane(t).question_dialog is True),
    C.SCREEN_PERMISSION: ("approvals/claude_permission.txt", lambda t: pane(t).permission_dialog is True),
    C.SCREEN_PLAN: ("approvals/claude_plan_narrow.txt", lambda t: extract_dialog(t, "claude").kind == KIND_PLAN),
    C.SCREEN_RESTING_PROMPT: ("startup_screens/release_notes_inline_resting.txt", lambda t: pane(t).resting_prompt is True),
    "trust_permissions": ("startup_screens/trust_dialog_permissions.txt", lambda t: startup_screen_kind(t) == SCREEN_TRUST),
    "cli_trust": ("../agent_manifests/fixtures/copilot-trust.txt", lambda t: cli_trust.decode(t) is not None),
    C.SCREEN_CODEX_APPROVAL: ("approvals/codex_command.txt", lambda t: classify_codex_pane(t).approval_dialog is True),
    C.SCREEN_CODEX_RESTING_PROMPT: ("codex_resting_prompt.txt", lambda t: classify_codex_pane(t).resting_prompt is True),
    "codex_trust": ("codex_trust.txt", lambda t: classify_codex_pane(t).trust_dialog is True
                    and startup_screen_kind(t) == "codex_trust"),
    C.SCREEN_LOGIN_CODE: ("login_code.txt", lambda t: pane(t).login_code is True),
    "oauth_login": ("oauth_login.txt", lambda t: startup_screen_kind(t) == "oauth_login"),
}
STARTUP_FIXTURES = {
    "trust": "startup_screens/trust_dialog.txt", "account_copy": "startup_screens/account_copy_belongs.txt",
    "bypass_permissions": "startup_screens/bypass_permissions_warning.txt", "chrome_extension": "startup_screens/chrome_extension.txt",
    "dev_channels": "startup_screens/dev_channels.txt", "effort_nudge": "startup_screens/effort_nudge.txt",
    "external_imports": "startup_screens/external_imports.txt", "login_method": "startup_screens/onboarding_login_method.txt",
    "mcp_server": "startup_screens/mcp_server_approval.txt", "onboarding_theme": "startup_screens/onboarding_theme.txt",
    "resume_picker": "startup_screens/resume_picker.txt", "codex_update": "startup_screens/codex_update_prompt.txt",
}


def manifest_fixture(screen: C.Screen):
    cli, rule = screen.id.split(":", 1)
    manifest = next(m for m in engine.manifests() if m.id == cli)
    for path in glob.glob(str(TESTS / "agent_manifests" / "fixtures" / "*.txt")) + glob.glob(str(MINE / "manifest" / "*.txt")):
        found = engine.evaluate(manifest, Path(path).read_text(encoding="utf-8"))
        if found is not None and found.rule == rule:
            return Path(path)
    return None


def test_every_table_entry_is_in_the_catalog():
    wanted = {kind for kind, _ in STARTUP_SCREEN_MARKERS} | set(DECODABLE_KINDS)
    wanted |= {screen for screen, _feed, _test in PANE_DIALOG_TESTS} | {screen for screen, _feed in PANE_STATE_SCREENS}
    wanted |= {screen for screen, _feed, _test in CODEX_DIALOG_TESTS} | {screen for screen, _feed in CODEX_STATE_SCREENS}
    wanted |= {screen for _kind, screen, _family in DIALOG_SCREENS}
    wanted |= {SCREEN_TRUST, SCREEN_HELD_PEER_MESSAGE}
    wanted |= {info.screen for info in RULE_INFOS}
    wanted |= {"%s:%s" % (m.id, r.id) for m in engine._builtin_manifests() for r in m.rules if r.state == "blocked"}
    assert wanted <= set(SCREENS), sorted(wanted - set(SCREENS))
    assert C.SCREEN_ASK == KIND_ASK and C.SCREEN_PLAN == KIND_PLAN
    assert C.SCREEN_PERMISSION == KIND_PERMISSION and C.SCREEN_CODEX_APPROVAL == KIND_CODEX


def test_every_extractor_kind_is_a_table_row_or_a_named_non_screen():
    kinds = {value for name, value in vars(extract).items() if name.startswith("KIND_")}
    assert kinds == {kind for kind, _screen, _family in DIALOG_SCREENS} | set(NON_SCREEN_KINDS)


def test_every_table_screen_has_a_fixture_registered_here():
    tabled = {screen for screen, _feed, _test in PANE_DIALOG_TESTS} | {screen for screen, _feed in PANE_STATE_SCREENS}
    tabled |= {screen for screen, _feed, _test in CODEX_DIALOG_TESTS} | {screen for screen, _feed in CODEX_STATE_SCREENS}
    tabled |= {screen for _kind, screen, _family in DIALOG_SCREENS}
    missing = {s for s in tabled if s not in RECOGNIZED and s not in STARTUP_FIXTURES and s not in {SCREEN_TRUST, "trust"}}
    assert not missing, sorted(missing)


def test_every_screen_has_a_reader_a_feed_and_a_family():
    for screen in SCREENS.values():
        assert screen.family and screen.readers and screen.feeds, screen
        assert set(screen.readers) <= set(C.READERS) and set(screen.feeds) <= set(C.FEEDS), screen


def test_a_registration_that_contradicts_the_catalog_fails_loudly():
    with pytest.raises(C.CatalogError):
        C.register("trust", family="codex", reader=C.READER_PANE_MARKERS, feed=C.FEED_LIGHT)
    with pytest.raises(C.CatalogError):
        C.register("x", family="claude", reader="nobody", feed=C.FEED_LIGHT)


@pytest.mark.parametrize("screen_id", sorted(SCREENS))
def test_every_screen_has_a_fixture_its_own_reader_recognizes(screen_id):
    screen = SCREENS[screen_id]
    if screen.readers == (C.READER_AGENT_MANIFEST,):
        assert manifest_fixture(screen) is not None, "no fixture makes %s's rule decide %s" % (screen.family, screen_id)
        return
    if screen_id in RECOGNIZED:
        rel, recognizes = RECOGNIZED[screen_id]
        assert recognizes(read(rel)), "%s does not recognize %s" % (screen_id, rel)
        return
    assert screen_id in STARTUP_FIXTURES, "screen %s has no fixture" % screen_id
    assert startup_screen_kind(read(STARTUP_FIXTURES[screen_id])) == screen_id


def test_the_count_per_family_is_what_the_tables_hold():
    counts = C.counts_by_family()
    assert counts["claude"] == 19 and counts["codex"] == 4 and counts["cli"] == 1
    assert sum(counts.values()) == len(SCREENS) == 40


def test_every_manifest_fixture_here_is_named_as_synthetic():
    readme = (MINE / "manifest" / "README.md").read_text(encoding="utf-8")
    unnamed = [p.stem for p in (MINE / "manifest").glob("*.txt") if p.stem not in readme]
    assert not unnamed, unnamed
