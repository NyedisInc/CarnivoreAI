"""What a server start may leave out, and what it must keep: documentation, page compression, cleaner setting, QR library."""

from __future__ import annotations

import gzip
import json
import os
import random
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from src.core import static_cache
from src.core.boot import shell_bundle

REPO = Path(__file__).resolve().parents[3]

MODULE = '''"""Module doc."""
from __future__ import annotations
import os

class Model:
    """Class doc."""

    def method(self):
        """Method doc."""

if os.sep:
    try:
        def inner():
            "Inner doc."
            assert False, "checks stay"
    finally:
        pass

async def fails():
    """Two
    lines."""
    raise ValueError("late")

def words():
    f"not a {1} docstring"
    return "words doc"

def same():
    "One text, twice."
    return "One text, twice."
'''


def _python(code: str, cwd: Path, **env: str) -> dict:
    """Run ``code`` in a fresh interpreter (the repo on its path). Output: the JSON object it printed last."""
    run = subprocess.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, timeout=120,
                         env={**os.environ, "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "", **env})
    assert run.returncode == 0, run.stderr[-2000:]
    return json.loads(run.stdout.strip().splitlines()[-1])


def test_our_modules_load_without_docstrings_and_lose_nothing_else(tmp_path: Path) -> None:
    """Function and module docs go; class docs, asserts, line numbers, a file that reads ``__doc__`` and other packages stay."""
    for package in ("ours/deep", "theirs"):
        folder = tmp_path / package
        folder.mkdir(parents=True)
        (folder / "__init__.py").write_text("")
        (folder / "mod.py").write_text(MODULE)
        (folder / "cli.py").write_text('"""Usage text."""\nTEXT = __doc__\n')
    (tmp_path / "ours" / "__init__.py").write_text("")
    code = f"""
import asyncio, json, traceback
import ours.deep  # looked into before the switch, as src/core is in the server
from src.core.perf_hooks import no_docstrings
no_docstrings.install({str(tmp_path / 'ours')!r})
import ours.deep.mod as m, ours.deep.cli as cli, theirs.mod as other
def line(run):
    try: run()
    except Exception as exc:
        last = traceback.extract_tb(exc.__traceback__)[-1]
        return [type(exc).__name__, last.lineno, last.line, last.filename.endswith("mod.py")]
print(json.dumps(dict(docs=[m.__doc__, m.inner.__doc__, m.fails.__doc__, m.Model.method.__doc__], cls=m.Model.__doc__, cli=cli.TEXT,
    words=m.words(), same=m.same(), other=[other.__doc__, other.inner.__doc__], raised=line(lambda: asyncio.run(m.fails())), check=line(m.inner))))
"""
    at = {text.strip(): number for number, text in enumerate(MODULE.splitlines(), start=1)}
    boom, check = 'raise ValueError("late")', 'assert False, "checks stay"'
    want = {
        "docs": [None] * 4, "cls": "Class doc.", "cli": "Usage text.", "words": "words doc", "same": "One text, twice.",
        "other": ["Module doc.", "Inner doc."],
        "raised": ["ValueError", at[boom], boom, True], "check": ["AssertionError", at[check], check, True],
    }
    assert _python(code, tmp_path) == want
    assert _python(code, tmp_path) == want, "the second run reads the cache files the first one wrote"
    assert _python("import json, ours.deep.mod as m; print(json.dumps([m.__doc__]))", tmp_path) == ["Module doc."]
    names = {p.name.split(".", 2)[2] for p in (tmp_path / "ours" / "deep" / "__pycache__").glob("mod.*")}
    assert names == {"opt-nodoc1.pyc", "pyc"}
    (tmp_path / "ours" / "deep" / "mod.py").write_text(MODULE.replace('"words doc"', '"edited words doc"'))
    assert _python(code, tmp_path)["words"] == "edited words doc"


def test_the_server_starts_tuned_and_a_tool_that_imports_it_does_not(tmp_path: Path) -> None:
    """Both switches stand before the first big import of ``python -m src.main``, and an ordinary import of the module has neither."""
    head = (REPO / "src" / "main.py").read_text(encoding="utf-8").split("import structlog", 1)[0]
    probe = "\nimport gc, json, sys\nprint(json.dumps([gc.get_threshold()[0], len([h for h in sys.path_hooks if 'no_docstrings' in h.__module__])]))\n"
    assert _python(head + probe, tmp_path) == [5000, 1]
    assert _python("__name__ = 'src.main'\n" + head + probe, tmp_path)[1] == 0


def test_the_qr_library_is_not_loaded_by_the_routes(tmp_path: Path) -> None:
    """Importing the three pairing modules leaves the QR library out; drawing a code loads it."""
    code = """
import json, sys
import src.api.auth, src.api.enrollment_routes as e, src.api.phone_link_routes as p
before = "qrcode" in sys.modules
print(json.dumps([before, e._render_qr("otpauth://totp/x?secret=ABC")[:26], p._qr_png("https://example.com/x")[:22]]))
"""
    assert _python(code, REPO) == [False, "data:image/svg+xml;base64,", "data:image/png;base64,"]


@pytest.fixture
def disk(tmp_path: Path):
    """The disk folder in use for one test. Output: its path."""
    static_cache.keep_on_disk(tmp_path / "cache" / "static-gzip")
    yield tmp_path / "cache" / "static-gzip"
    static_cache.keep_on_disk(None)


def test_a_kept_compression_is_read_back_and_a_damaged_one_is_never_served(disk: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A good entry saves the compression; every kind of wrong entry is replaced by the right bytes."""
    raw = random.Random(1).randbytes(static_cache.DISK_MIN_BYTES) + b"tail"
    first = static_cache.compress(raw)
    (entry,) = disk.iterdir()
    assert gzip.decompress(first) == raw and entry.read_bytes() == first and entry.stat().st_mode & 0o777 == 0o600
    with monkeypatch.context() as patch:
        patch.setattr(static_cache.gzip, "compress", lambda *a, **k: pytest.fail("compressed again"))
        assert static_cache.compress(raw) == first
    wrong = {
        "another text": gzip.compress(raw[:-1] + b"X"), "a shorter text": gzip.compress(raw[:-1]), "a longer text": gzip.compress(raw + b"X"),
        "cut short": first[:-20], "no checksum": first[:-8], "bad checksum": first[:-8] + b"\0" * 8, "more after it": first + b"X",
        "a bomb": gzip.compress(b"\0" * 50_000_000), "not gzip": b"<html>", "empty": b"", "bare zlib": zlib.compress(raw),
    }
    for name, data in wrong.items():
        entry.write_bytes(data)
        served = static_cache.compress(raw)
        assert served != data and gzip.decompress(served) == raw, name
        assert gzip.decompress(entry.read_bytes()) == raw, f"{name}: not repaired"


def test_a_folder_that_cannot_be_used_costs_nothing_and_old_entries_go(disk: Path, tmp_path: Path) -> None:
    """Small texts stay out, an unusable folder still gives the bytes, and only entries nobody asked for are dropped."""
    big = b"x" * static_cache.DISK_MIN_BYTES
    assert gzip.decompress(static_cache.compress(b"small")) == b"small" and not disk.exists()
    assert static_cache.drop_unused_on_disk() == 0, "no folder yet"
    static_cache.compress(big)
    (disk / "older.gz").write_bytes(b"old")
    assert static_cache.drop_unused_on_disk() == 1 and len(list(disk.iterdir())) == 1
    (tmp_path / "file").write_text("in the way")
    static_cache.keep_on_disk(tmp_path / "file" / "below")
    assert gzip.decompress(static_cache.compress(big)) == big


def test_the_brace_check_answers_as_the_character_walk_did() -> None:
    """The faster check gives the old answer on every mix of braces, strings, escapes, comments and line ends."""

    def walk(text: str) -> bool:
        """The rule, one character at a time (what the check did before)."""
        depth = i = 0
        while i < len(text):
            if text.startswith("/*", i):
                end = text.find("*/", i + 2)
                if end < 0:
                    return False
                i = end + 2
                continue
            if text[i] in "\"'":
                quote = text[i]
                i += 1
                while i < len(text) and text[i] != quote:
                    if text[i] == "\n":
                        return False
                    i += 2 if text[i] == "\\" else 1
                if i >= len(text):
                    return False
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            if depth < 0:
                return False
            i += 1
        return depth == 0

    pick = random.Random(7)
    pieces = ["{", "}", "{}", '"', "'", "\\", "\n", "/*", "*/", "/", "*", "a", " "]
    texts = ["".join(pick.choices(pieces, k=pick.randint(0, 14))) for _ in range(60_000)]
    assert 5_000 < sum(map(walk, texts)) < 55_000, "both answers must be in the sample"
    assert [t for t in texts if shell_bundle._css_braces_balanced(t) != walk(t)] == []
