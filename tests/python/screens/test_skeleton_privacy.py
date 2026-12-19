
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.core.screens.skeleton import clean_skeleton, skeleton_hash, skeleton_of
from src.core.screens.store import NewScreenStore, list_screens

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

PRIVATE = [
    "Enter this code: WDJB-MJHT",
    "call John Smith re: payroll",
    "the invoice for Acme Corp is due friday",
    "remind me to email Dana about the offer",
]


@pytest.mark.parametrize("secret", ["WDJB-MJHT", "John Smith", "payroll", "Acme", "Dana"])
def test_private_words_and_letter_only_codes_never_reach_a_skeleton(secret: str) -> None:
    text = "\n".join(["", ""] + PRIVATE + ["Do you want to proceed?", "  1. Yes", "  2. No", "Esc to cancel"])
    assert secret not in skeleton_of(text)


def test_a_letter_only_code_keeps_its_place_as_a_placeholder() -> None:
    assert "Enter this code: <code>" in skeleton_of("Enter this code: WDJB-MJHT\nEsc to cancel")


def test_known_screens_keep_their_title_options_and_footer() -> None:
    codex = skeleton_of((FIXTURES / "codex_trust.txt").read_text())
    for kept in ("Welcome to Codex", "<n>. Yes, continue", "<n>. No, quit", "Press enter to continue"):
        assert kept in codex.splitlines(), codex
    assert "/tmp/work" not in codex and "running Codex" not in codex
    login = skeleton_of((FIXTURES / "login_code.txt").read_text())
    for kept in ("Login", "Paste code here if prompted", "esc to cancel"):
        assert kept in login.splitlines(), login
    assert "Some earlier output" not in login and "false in settings.json" not in login


@pytest.mark.parametrize("name,kept", [
    ("droid-selection_menu_blocker", ["choose a model", "> <input>", "↑/↓ navigate enter select esc cancel"]),
    ("cursor-write_file_approval", ["write to this file?", "proceed (y)", "reject & propose changes"]),
    ("amp-approval_footer", ["run this command?", "approve allow all for this session deny with feedback"]),
])
def test_manifest_fixtures_keep_what_identifies_them(name: str, kept: list) -> None:
    lines = skeleton_of((FIXTURES / "manifest" / (name + ".txt")).read_text()).splitlines()
    for line in kept:
        assert line in lines, (name, lines)
    assert "rm -rf build" not in lines and "src/app.py" not in lines


def test_every_fixture_still_has_a_skeleton() -> None:
    for path in list(FIXTURES.glob("*.txt")) + list((FIXTURES / "manifest").glob("*.txt")):
        assert skeleton_of(path.read_text()), path.name


def test_cleaning_a_stored_skeleton_is_idempotent_and_drops_what_the_new_rules_drop() -> None:
    old = "Login\ncall John Smith re: payroll\nEnter this code: WDJB-MJHT\n<n>. Yes\nEsc to cancel"
    cleaned = clean_skeleton(old)
    assert cleaned.splitlines() == ["Login", "Enter this code: <code>", "<n>. Yes", "Esc to cancel"]
    assert clean_skeleton(cleaned) == cleaned


def test_stored_rows_are_cleaned_on_read_and_scrubbed_from_the_file(tmp_path: Path) -> None:
    path = tmp_path / "new_screens.db"
    store = NewScreenStore(path)
    old = "Login\ncall John Smith re: payroll\nEnter this code: WDJB-MJHT\nEsc to cancel"
    store.record("oldhash", old, "waiting_no_dialog", "claude", NOW)
    store.record("otherhash", "call John Smith re: payroll", "waiting_no_dialog", "claude", NOW)
    shown = list_screens(path)
    assert [r["skeleton"] for r in shown] == ["Login\nEnter this code: <code>\nEsc to cancel"] and "WDJB" not in str(shown)
    store.scrub()
    raw = sqlite3.connect(path).execute("select hash, skeleton from new_screens").fetchall()
    assert len(raw) == 1 and "John" not in raw[0][1] and "WDJB" not in raw[0][1]
    assert raw[0][0] == skeleton_hash(raw[0][1])


def test_building_the_capture_scrubs_rows_filed_before_a_rule_existed(tmp_path: Path) -> None:
    from src.core.screens import wiring

    NewScreenStore(tmp_path / "new_screens.db").record(
        "oldhash", "Login\ncall John Smith re: payroll\nEsc to cancel", "waiting_no_dialog", "claude", NOW)
    wiring.build_new_screen_capture(lambda: tmp_path, lambda fn, *args: fn(*args), lambda: False)
    raw = sqlite3.connect(tmp_path / "new_screens.db").execute("select skeleton from new_screens").fetchall()
    assert raw == [("Login\nEsc to cancel",)]


def test_a_failing_scrub_never_stops_the_build(tmp_path: Path) -> None:
    from src.core.screens import wiring

    (tmp_path / "new_screens.db").write_bytes(b"this is not a database at all")
    wiring.build_new_screen_capture(lambda: tmp_path, lambda fn, *args: fn(*args), lambda: False)



STORED_PROSE = [
    ("return the call to Jane Doe", ("Jane", "Doe")),
    ("remove Jane Doe from payroll", ("Jane", "payroll")),
    ("● Jane Doe owes us money", ("Jane", "money")),
    ("code wdjb-mjht, press enter", ("wdjb", "mjht")),
]


@pytest.mark.parametrize("line,private", STORED_PROSE)
def test_a_stored_outline_line_keeps_its_shape_and_loses_its_private_words(line: str, private: tuple) -> None:
    cleaned = clean_skeleton("Login\n" + line + "\nEsc to cancel")
    assert not any(word in cleaned for word in private), cleaned
    assert "<w>" in cleaned and cleaned.splitlines()[0] == "Login" and cleaned.splitlines()[-1] == "Esc to cancel"
    assert clean_skeleton(cleaned) == cleaned


def test_the_vocabulary_covers_every_word_the_dialog_rules_look_for() -> None:
    from src.core.screens import skeleton as sk

    assert sk._ACTION_WORDS | sk._TITLE_STARTERS | sk._HEADINGS <= sk.SCREEN_VOCABULARY
    assert {"codex", "option", "prefer", "change"} <= sk.SCREEN_VOCABULARY and len(sk.SCREEN_VOCABULARY) < 200


def test_a_live_capture_masks_words_after_deciding_what_is_dialog_shaped() -> None:
    out = skeleton_of("Do you trust Jane Doe's folder?\n  1. Yes, continue\n  2. No, quit\nPress enter to continue")
    assert out.splitlines() == ["Do you trust <w> <w> <w>?", "<n>. Yes, continue", "<n>. No, quit", "Press enter to continue"]


def test_the_same_screen_is_not_filed_twice_after_the_update(tmp_path: Path) -> None:
    screen = "Do you trust Jane Doe's folder?\n  1. Yes, continue\n  2. No, quit\nPress enter to continue"
    old = "Do you trust Jane Doe's folder?\n<n>. Yes, continue\n<n>. No, quit\nPress enter to continue"
    store = NewScreenStore(tmp_path / "new_screens.db")
    store.record(skeleton_hash(old), old, "waiting_no_dialog", "claude", NOW)
    store.scrub()
    fresh = skeleton_of(screen)
    assert store.record(skeleton_hash(fresh), fresh, "waiting_no_dialog", "claude", NOW) is False
    assert len(list_screens(tmp_path / "new_screens.db")) == 1



LEAKS = [
    ("Do you want to create jane_doe_contract.pdf?", ("jane", "doe", "contract", "pdf")),
    ("Yes, and don't ask again for acme_payroll - send_invoice", ("acme", "payroll", "send", "invoice")),
    ("Allow 'payroll'?", ("payroll",)),
    ("Allow O'Brien", ("Brien", "O'")),
    ("Allow <janedoe>", ("janedoe",)),
    ("Allow <email>jane", ("jane",)),
    ("Allow Mary-Jane Watson-Smith", ("Mary", "Jane", "Watson", "Smith")),
    ("Allow acme2024 and q4_jane", ("acme", "jane", "q<n>_")),
    ("Allow José Müller", ("José", "Müller", "Jos", "ller")),
    ("Allow 田中太郎", ("田中", "太郎")),
    ("Allow Иван Петров", ("Иван", "Петров")),
    ("Allow J. Doe", ("J.", "Doe")),
    ("Allow J Doe", ("J ", "Doe")),
    ("Allow ACME CORP", ("ACME", "CORP")),
    ("Allow O’Brien and Mary’s files", ("Brien", "Mary")),
    ("Allow `payroll` and `jane`", ("payroll", "jane")),
    ("Allow @janedoe and @acme_corp", ("janedoe", "acme")),
    ("Allow janedoe.example.org", ("janedoe", "example")),
    ("Allow report.final.v2.backup.tar.gz", ("report", "final", "backup", "tar", "gz")),
    ("Allow snake_case_name kebab-case-name camelCaseName", ("snake", "kebab", "camel", "Case", "name")),
    ("Allow _jane_ and __doe__", ("jane", "doe")),
]


@pytest.mark.parametrize("line,private", LEAKS)
def test_masking_leaves_no_word_that_is_not_known(line: str, private: tuple) -> None:
    from src.core.screens.skeleton import mask_words, shape_line

    masked = mask_words(shape_line(line))
    assert not any(fragment in masked for fragment in private), masked
    assert mask_words(masked) == masked


def test_every_attack_line_keeps_its_leading_dialog_word_and_survives_the_whole_pipeline() -> None:
    for line, private in LEAKS:
        out = clean_skeleton(line)
        assert out.startswith(line.split()[0]) or out == "", (line, out)
        assert not any(fragment in out for fragment in private), out
        assert clean_skeleton(out) == out


def test_the_start_up_scrub_cleans_an_old_row_holding_these_strings(tmp_path: Path) -> None:
    old = "\n".join(["Login"] + [line for line, _ in LEAKS[:6]] + ["Esc to cancel"])
    NewScreenStore(tmp_path / "new_screens.db").record(skeleton_hash(old), old, "waiting_no_dialog", "claude", NOW)
    from src.core.screens import wiring

    wiring.build_new_screen_capture(lambda: tmp_path, lambda fn, *args: fn(*args), lambda: False)
    (stored,) = sqlite3.connect(tmp_path / "new_screens.db").execute("select skeleton from new_screens").fetchall()
    for _line, private in LEAKS[:6]:
        assert not any(fragment in stored[0] for fragment in private), stored[0]
    assert stored[0].splitlines()[0] == "Login" and stored[0].splitlines()[-1] == "Esc to cancel"


def test_a_known_screens_skeleton_is_what_it_was() -> None:
    assert skeleton_of((FIXTURES / "codex_trust.txt").read_text()) == "Welcome to Codex\n<n>. Yes, continue\n<n>. No, quit\nPress enter to continue"
    assert skeleton_of((FIXTURES / "login_code.txt").read_text()) == (
        "❯\nLogin\nBrowser didn't open? Use the URL below to sign in (c to copy)\n<url>\nPaste code here if prompted\n>\nesc to cancel")
    assert skeleton_of((FIXTURES / "oauth_login.txt").read_text()) == "<url>\nPaste code here if prompted >"
