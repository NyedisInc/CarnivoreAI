
from __future__ import annotations

import random
import time
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.core.screens.skeleton import clean_skeleton, mask_words, shape_line, skeleton_hash, skeleton_of
from src.core.screens.store import NewScreenStore

FIXTURES = Path(__file__).parent / "fixtures"

KNOWN_HASHES = [
    "7e1222016b700a2a",
    "59bf8aa3187d29c3",
    "d5c0616711bbf7e7",
    "8127afce9654cd70",
    "941c196052c24bcd",
    "28fb8de5c3cf8ddf",
    "f9be43488fe3d990",
    "9bfe29d40783f269",
    "99c8057fa39bf846",
    "b03c28218daba8f0",
    "79c35c5e0366fc46",
    "8823e7502e143035",
    "8823e7502e143035",
    "3716d744af802c9b",
]

_PIECES = ["tab", "tab\u2019s", "tab's", "Esc", "enter", "press", "to", "cancel", "Yes", "No", "choose", "your", "theme", "Login", "(y)", "[x]", "1.", "2)",
           "❯", "›", ">", "│", "┃", "|", "<w>", "<n>", "<code>", "jane_doe", "O\u2019Brien", "a", "b", "x", "Ⓐ", "e\u0301", "session", "has", "ended",
           "a@b.io", "/Users/alice/x", "WDJB-MJHT", "42", "https://e.io/aaaaaaaaaaaaaaaaaaaaaaaa", ":", ",", ".", "(", ")", "\u00e9", "ü"]


def _random_screen(rng: random.Random) -> str:
    lines = []
    for _ in range(rng.randint(1, 8)):
        sep = rng.choice([" ", " ", "", "  "])
        lines.append(sep.join(rng.choice(_PIECES) for _ in range(rng.randint(1, 12))))
    return "\n".join(lines)


def test_curly_apostrophe_footer_is_filed_once() -> None:
    screen = "Allow this?\n1. Yes\nThis tab\u2019s session has ended"
    once = skeleton_of(screen)
    assert clean_skeleton(once) == once
    assert skeleton_hash(clean_skeleton(once)) == skeleton_hash(once)


def test_the_whole_cleaning_path_is_a_fixed_point_for_random_screens() -> None:
    rng = random.Random(3517)
    for _ in range(4000):
        screen = _random_screen(rng)
        once = skeleton_of(screen)
        assert clean_skeleton(once) == once, (screen, once)
        stored = clean_skeleton(screen)
        assert clean_skeleton(stored) == stored, (screen, stored)


def test_a_very_long_outline_is_cut_on_a_whole_line_so_it_stays_a_fixed_point() -> None:
    raw = "\n".join("1. Yes" for _ in range(400))
    once = clean_skeleton(raw)
    assert len(once) <= 2000 and once.splitlines()[-1] == "<n>. Yes"
    assert clean_skeleton(once) == once


def test_stripping_box_edges_takes_linear_time() -> None:
    def cpu_seconds(count: int, repeats: int) -> float:
        line = "x" + " \u2502" * count + "y"
        runs = []
        for _ in range(repeats):
            start = time.process_time()
            shape_line(line)
            runs.append(time.process_time() - start)
        return min(runs)

    small, large = cpu_seconds(2000, 5), cpu_seconds(32000, 1)
    assert large < max(small, 1e-4) * 64, (small, large)


def test_known_screens_keep_their_hashes() -> None:
    found = [skeleton_hash(skeleton_of(p.read_text())) for p in sorted(FIXTURES.glob("**/*.txt"))]
    assert found == KNOWN_HASHES


def test_circled_letters_and_combining_marks_do_not_survive_the_mask() -> None:
    assert mask_words("trust \u24b6\u24d1 J\u0301ane") == "trust <w> <w>"
    assert "\u0301" not in mask_words("yes\u0301 (\u24b6)") and "\u24b6" not in mask_words("yes\u0301 (\u24b6)")


def test_two_screens_that_mask_alike_share_one_outline() -> None:
    assert skeleton_of("Choose your theme") == skeleton_of("Choose your plan") == "Choose your <w>"


def test_the_scrub_merges_a_row_whose_hash_changes_into_the_existing_one(tmp_path: Path) -> None:
    clean = "Allow this?\n<n>. Yes"
    old = clean + "\nThis tab\u2019s session has ended"
    path = tmp_path / "new_screens.db"
    store = NewScreenStore(path)
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    store.record(skeleton_hash(clean), clean, "t", "f", now)
    store.record("filedtwice", old, "t", "f", now - timedelta(hours=1))
    store.scrub()
    rows = sqlite3.connect(path).execute("select hash, skeleton, seen from new_screens").fetchall()
    assert rows == [(skeleton_hash(clean), clean, 2)]
