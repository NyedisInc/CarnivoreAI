
from __future__ import annotations

import ast
import itertools
import re
import subprocess
from pathlib import Path
from typing import Dict, Iterator, List, Pattern, Tuple

import pytest

from scripts.maintenance import huddle_rename_rules as rules
from scripts.maintenance.plugin_rename_rules import glob_to_regex
from tests.python.naming import huddle_scan as scan
from tests.python.naming.huddle_scan import ScanError

REPO_ROOT = Path(__file__).resolve().parents[3]
WORD = re.compile(r"huddle", re.I)

KEY_CEILING = 0

MIN_CATALOG_ENTRIES = 10_000
MIN_MANIFESTS = 5
MIN_PYTHON_FILES = 100
MIN_DOC_FILES = 20
MIN_SCANNED_FILES = 1000

MAX_EXTRA_EXCLUDED_GLOBS = 9
EXTRA_EXCLUDED_GLOBS: Tuple[str, ...] = (
    "tests/python/naming/test_no_user_facing_huddle.py",
    "tests/python/naming/huddle_scan.py",
    "docs/*history*.md",
    "docs/cplug-self-containment-audit.md",
    "RELEASE-NOTES.md",
    "tests/fixtures/crate/**/*",
    "src/core/schema_ledger/data/huddle.*",
    "**/package-lock.json",
    "**/*.png",
)
EXCLUDED = tuple(rules.EXCLUDED_REGEXES) + tuple(glob_to_regex(g) for g in EXTRA_EXCLUDED_GLOBS)

KEPT_ALLOWED_EXTRA: Dict[str, str] = {
    "slice S10: the bundled skill's folder and its extension convention": r"skills/bundled/huddle|extends: \x27?huddle\x27?|extensions\(\x22huddle|huddle-joe",
    "slice S5: the old route prefix the host still serves": r"/cplugs/huddle|cplugs/huddle",
    "slice S8: the stored config field": r"agent_huddle_tools|mcp\.agent_huddle",
    "kept kind id: the attention kind, channel source kind and Pack key": r"source_kind[=:] ?[\x22\x27]huddle[\x22\x27]|source_kind\\?[\x22\x27]? ?=\\?\x22huddle|kind === \x27huddle\x27|case \x27huddle\x27",
    "kept message ref scheme huddle:msg:<id>": r"huddle:msg:",
    "kept legacy tool and retired widget names": r"core\.huddle-[\w-]+|huddle\.(?:chat|swarm|post|group|question|fold_all|status_fold_all)\b|huddle-project-lead",
}
KEPT: Tuple[Pattern[str], ...] = tuple(rx for _, rx in rules.INVARIANT_PATTERNS) + tuple(re.compile(rx) for rx in KEPT_ALLOWED_EXTRA.values())
KEY_ALLOWED: Dict[str, Tuple[str, str]] = {
    "docstring examples of the old string prefix the host still accepts for a renamed plugin": (
        "src/plugins/sdk/renamed_from.py", r"Example: (?:string_prefixes|key_allowed)\("),
    "history: the 2026-10 extraction's key target, renamed again in slice B": ("docs/cplugs.md", r"renamed (?:again )?to `cplug\.taskmanager\.\*` on 2026-11-30"),
    "history: the R0 swarm key rename, renamed again in slice B": (
        "tests/python/swarm_naming/test_catalog_swarm_name.py", r"renamed from ``cplug\.huddle\.pack\.\*`` in R0"),
}
_KEY_ROWS: List[Tuple[Pattern[str], Pattern[str]]] = [(glob_to_regex(g), re.compile(rx)) for g, rx in KEY_ALLOWED.values()]
KEY_PATTERN = next(rx for name, rx in rules.INVARIANT_PATTERNS if name == rules.OLD_STRING_KEY_ROW)

PROSE_ALLOWED: Dict[str, Tuple[str, str]] = {
    "a search alias: people still type the old word": ("client/js/i18n/catalog.en.js", r"'settings\.item\.mcp_server\.keywords'"),
    "names the live JSON field huddle (slice S8)": ("src/api/mcp_admin_routes.py", r"give huddle, swarm, app_settings"),
    "slice S10: the bundled skill's section title, which the add-on convention cites": (
        "src/core/skills/bundled/huddle/SKILL.md", r"Extending the huddle rules"),
    "slice S10: the bundled skill's frontmatter name": ("src/core/skills/bundled/huddle/SKILL.md", r"^name: huddle$"),
}
_PROSE_ROWS: List[Tuple[Pattern[str], Pattern[str]]] = [(glob_to_regex(g), re.compile(rx)) for g, rx in PROSE_ALLOWED.values()]
ASSIGNMENT_ALLOWED: Dict[str, Tuple[str, str]] = {
    "the guide changelog says what each past revision said": ("src/plugins/taskmanager/guide_rev.py", "TASK_MANAGER_GUIDE_CHANGELOG"),
}
ATTRIBUTION_ALLOWED: Tuple[str, ...] = (
    r"Joe \(ccsliinc\)|Adam \(Adoom666\)",
    r"\b(?:Joe|Adam):|\b(?:Joe|Adam),(?= verbatim| \d{4}-\d\d-\d\d)",
    r"\bverbatim\b|\bOld ruling\b",
    r"\bitem \x22",
)
ATTRIBUTION = re.compile("|".join(f"(?:{rx})" for rx in ATTRIBUTION_ALLOWED))
FRAMING_WORDS = ("said|says|asked|wrote|ruled|replied|answered|quoted|reversed|verbatim|in|for|the|same|day|also|then|and|his|pick|picks|"
                 "item|task|manager|ruling|rev|guide|answer|after|seeing|section|work|by|point|from|on|part|round")
FRAMING = re.compile(rf"(?:\s|[,:()#./*_\-]|\d+|(?:{FRAMING_WORDS})(?![A-Za-z]))*")
MAX_ATTRIBUTION_LOOKBACK_LINES = 3
MAX_RULES_EXCLUDED_GLOBS = 27
MAX_RULES_KEPT_PATTERNS = 11

BARE_WORD = re.compile(r"huddle(?:s|'s)?", re.I)
PEEL = "*_()[]\"'`.,;:!?<>“”"
DOC_CODE = re.compile(r"`[^`\n]*`|<code>.*?</code>|\bid=\"[^\"]*\"")

CATALOG_GLOBS = ("client/js/i18n/catalog.en.js", "web/src/plugins/*/catalog*.js")
MANIFEST_GLOB = "src/plugins/*/carnivore.toml"
DOC_GLOBS = ("docs/*.md", "docs/**/*.md", "client/style-guide/sections/*.html", "src/core/skills/bundled/*/SKILL.md")
GLOB_FILE_FLOORS: Dict[str, int] = {
    "client/js/i18n/catalog.en.js": 1, "web/src/plugins/*/catalog*.js": 10, MANIFEST_GLOB: 10,
    "docs/*.md": 100, "docs/**/*.md": 100, "client/style-guide/sections/*.html": 20, "src/core/skills/bundled/*/SKILL.md": 2,
}


def tracked_files() -> List[str]:
    done = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=False)
    if done.returncode != 0:
        raise ScanError(f"git ls-files failed ({done.returncode}): {done.stderr[-200:]!r}")
    paths = [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]
    if not paths:
        raise ScanError("git ls-files listed no files")
    return [p for p in paths if not any(rx.match(p) for rx in EXCLUDED)]


def in_scope(paths: List[str], globs: Tuple[str, ...]) -> List[str]:
    rows = [glob_to_regex(g) for g in globs]
    return [p for p in paths if any(rx.match(p) for rx in rows)]


def read(path: str) -> str:
    return scan.read_text(REPO_ROOT, path, rules.MAX_TEXT_BYTES, strict=True)


def strip_kept(text: str) -> str:
    for rx in KEPT:
        text = rx.sub(" ", text)
    return text


def says_huddle(text: str) -> bool:
    return any(BARE_WORD.fullmatch(tok.strip(PEEL)) for tok in strip_kept(text).split())


def is_prose_hit(text: str) -> bool:
    return any(ch.isspace() for ch in text.strip()) and says_huddle(text)


def allowed(path: str, line: str) -> bool:
    return scan.first_match(_PROSE_ROWS, path, line) is not None


def catalog_value_hits(paths: List[str]) -> Tuple[int, List[str]]:
    seen, hits = 0, []
    for path in in_scope(paths, CATALOG_GLOBS):
        text = read(path)
        seen += scan.catalog_entry_count(text)
        hits += [f"{path}:{no}: {value[:100]}" for no, line, value in scan.catalog_values(text) if says_huddle(value) and not allowed(path, line)]
    return seen, hits


def manifest_hits(paths: List[str]) -> Tuple[int, List[str]]:
    files = in_scope(paths, (MANIFEST_GLOB,))
    hits = [f"{path}: {key}: {value.strip()[:100]}" for path in files for key, value in scan.toml_strings(read(path), path)
            if is_prose_hit(value) and not allowed(path, value)]
    return len(files), hits


def python_string_hits(paths: List[str]) -> Tuple[int, List[str]]:
    parsed, hits = 0, []
    for path in (p for p in paths if p.startswith("src/") and p.endswith(".py")):
        text = read(path)
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            raise ScanError(f"{path} does not parse: {exc}") from exc
        parsed += 1
        records = set().union(*(scan.assignment_lines(tree, name) for p, name in ASSIGNMENT_ALLOWED.values() if p == path))
        lines = text.splitlines()
        hits += [f"{path}:{no}: {text.strip()[:100]}" for no, text in scan.string_texts(tree, records)
                 if is_prose_hit(text) and not allowed(path, lines[no - 1])]
    return parsed, hits


def doc_prose_lines(path: str, text: str) -> List[str]:
    lines = text.splitlines()
    if not path.endswith(".md"):
        return [DOC_CODE.sub(" ", line) for line in lines]
    return scan.blank_attributed_quotes(scan.mask_markdown_code(lines, DOC_CODE), ATTRIBUTION, MAX_ATTRIBUTION_LOOKBACK_LINES, FRAMING)


def doc_prose_hits(paths: List[str]) -> Tuple[int, List[str]]:
    files, hits = in_scope(paths, DOC_GLOBS), []
    for path in files:
        text = read(path)
        originals = text.splitlines()
        hits += [f"{path}:{no}: {originals[no - 1].strip()[:100]}" for no, bare in enumerate(doc_prose_lines(path, text), 1)
                 if says_huddle(bare) and not allowed(path, originals[no - 1])]
    return len(files), hits


def code_name_count(text: str) -> int:
    return len(WORD.findall(strip_kept(KEY_PATTERN.sub(" ", text)))) if WORD.search(text) else 0


def key_counts(paths: List[str]) -> Tuple[int, int]:
    scanned = keys = 0
    for path in paths:
        text = scan.read_text(REPO_ROOT, path, rules.MAX_TEXT_BYTES, strict=False)
        if not text:
            continue
        scanned += 1
        for line in text.splitlines():
            if not WORD.search(line):
                continue
            if KEY_PATTERN.search(line) and scan.first_match(_KEY_ROWS, path, line) is None:
                keys += 1
    return scanned, keys


def test_the_ratchet_police_read_every_table() -> None:
    from scripts.design.ratchet_reading import ratchets_in_source

    me = "tests/python/naming/test_no_user_facing_huddle.py"
    read_back = ratchets_in_source(me, Path(__file__).read_text(encoding="utf-8"))
    tables = {"KEPT_ALLOWED_EXTRA": KEPT_ALLOWED_EXTRA, "KEY_ALLOWED": KEY_ALLOWED, "PROSE_ALLOWED": PROSE_ALLOWED,
              "ASSIGNMENT_ALLOWED": ASSIGNMENT_ALLOWED, "ATTRIBUTION_ALLOWED": ATTRIBUTION_ALLOWED}
    expected = {f"{me}:{name}#entries": len(rows) for name, rows in tables.items()}
    expected.update({f"{me}:KEY_CEILING": KEY_CEILING,
                     f"{me}:MAX_EXTRA_EXCLUDED_GLOBS": MAX_EXTRA_EXCLUDED_GLOBS, f"{me}:MAX_ATTRIBUTION_LOOKBACK_LINES": MAX_ATTRIBUTION_LOOKBACK_LINES,
                     f"{me}:MAX_RULES_EXCLUDED_GLOBS": MAX_RULES_EXCLUDED_GLOBS, f"{me}:MAX_RULES_KEPT_PATTERNS": MAX_RULES_KEPT_PATTERNS})
    assert read_back == expected
    assert len(EXTRA_EXCLUDED_GLOBS) <= MAX_EXTRA_EXCLUDED_GLOBS, "an exclusion was added; never raise the ceiling"


def test_the_rule_set_has_not_grown() -> None:
    assert len(rules.EXCLUDED_GLOBS) <= MAX_RULES_EXCLUDED_GLOBS, "an exclusion was added to the rule set; never raise the ceiling"
    assert len(rules.INVARIANT_PATTERNS) <= MAX_RULES_KEPT_PATTERNS, "a kept-name pattern was added to the rule set; never raise the ceiling"


def test_every_scanned_glob_matches_files(paths: List[str]) -> None:
    short = {g: (len(in_scope(paths, (g,))), floor) for g, floor in GLOB_FILE_FLOORS.items() if len(in_scope(paths, (g,))) < floor}
    assert not short, f"globs that match too few files (found, floor): {short}"
    assert set(GLOB_FILE_FLOORS) == {*CATALOG_GLOBS, MANIFEST_GLOB, *DOC_GLOBS}, "every scanned glob needs a floor"


@pytest.fixture(scope="module")
def paths() -> List[str]:
    return tracked_files()


def test_scan_fails_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, b"", b""))
    with pytest.raises(ScanError):
        tracked_files()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 128, b"", b"no git"))
    with pytest.raises(ScanError):
        tracked_files()
    (tmp_path / "bad.md").write_bytes(b"\xff\xfe not text")
    with pytest.raises(ScanError):
        scan.read_text(tmp_path, "bad.md", 1000, strict=True)


@pytest.mark.parametrize("text,expected", [
    ("the huddle plugin is off", True), ("huddle.db is at rung 3", False), ("huddle", False), ("send huddle_artifact or url", False),
    ("the task manager is off", False), ("open /cplugs/huddle/lists now", False), ("see huddle-model for it", False),
])
def test_prose_detector_goes_red_and_stays_quiet(text: str, expected: bool) -> None:
    assert is_prose_hit(text) is expected


@pytest.mark.parametrize("doc,hit", [
    ('the huddle list is shown on the left.', True),
    ('the toast says "huddle: a send failed" today.', True),
    ('Joe (ccsliinc), 2026-10-05: "the huddle needs groups".', False),
    ('Joe, verbatim: "add grouping to the\nhuddle, and drag items"', False),
    ('Adam (Adoom666), 2026-10-13,\nquoted in #12:\n"the huddle half goes to Joe".', False),
    ('Joe (ccsliinc) ruled it.\n\nThen "the huddle" moved.', True),
    ('Old ruling: "the huddle" (2026-10-02); the huddle states stay.', True),
    ('see `huddle` in the code.', False),
    ('Joe (ccsliinc) wants the toast "huddle: a send failed" renamed.', True),
    ('Joe, 2026-10-01, ruled it.\n\n\n\n"huddle needs you".', True),
    ('Joe, 2026-10-01, ruled it.\nA\nB\n"huddle needs you".', True),
    ('Joe, Adam and every agent see the "huddle" tab label.', True),
    ('Open the item "x" then the "huddle tab" label.', True),
    ('Joe: the 5" panel was too small.\nThe huddle tab sits left of "files".', True),
    ('Joe, 2026-10-05: "the huddle" and "the huddle tab" are his words.', True),
    ('Joe (ccsliinc), 2026-10-03, after seeing section 10 work, verbatim: "ah give\nme the huddle."', False),
])
def test_doc_quotes_from_an_operator_are_records(doc: str, hit: bool) -> None:
    assert any(says_huddle(line) for line in doc_prose_lines("docs/x.md", doc)) is hit


@pytest.mark.parametrize("line,values", [
    ("    'a.b': 'the huddle tab',", ["the huddle tab"]),
    ('    \'a.b\': "the huddle\'s tab",', ["the huddle's tab"]),
    ("    'a.kind': { one: 'huddle', other: 'huddles' },", ["huddle", "huddles"]),
    ("        other: 'huddle items',", ["huddle items"]),
    ("    // 'a.b': 'huddle'", []),
])
def test_catalog_reader_sees_every_value_shape(line: str, values: List[str]) -> None:
    assert [v for _, _, v in scan.catalog_values(line)] == values


def test_user_facing_text_never_says_huddle(paths: List[str]) -> None:
    seen, catalog = catalog_value_hits(paths)
    manifests, toml = manifest_hits(paths)
    parsed, python = python_string_hits(paths)
    docs_scanned, docs = doc_prose_hits(paths)
    floors = (seen, MIN_CATALOG_ENTRIES), (manifests, MIN_MANIFESTS), (parsed, MIN_PYTHON_FILES), (docs_scanned, MIN_DOC_FILES)
    assert all(n >= floor for n, floor in floors), f"scope scanned too little: catalog {seen}, manifests {manifests}, python {parsed}, docs {docs_scanned}"
    hits = {"catalog values": catalog, "manifest strings": toml, "python strings": python, "docs and skills": docs}
    report = "\n".join(f"{name} ({len(rows)}):\n  " + "\n  ".join(rows[:12]) for name, rows in hits.items() if rows)
    assert not report, "the old name is still user-facing; say Task Manager:\n" + report


def test_catalog_keys_only_go_down(paths: List[str]) -> None:
    scanned, keys = key_counts(paths)
    assert scanned >= MIN_SCANNED_FILES, f"scope scanned too little: {scanned} files"
    assert keys <= KEY_CEILING, f"cplug.huddle.* key lines rose to {keys} (ceiling {KEY_CEILING}); never raise it"


@pytest.mark.parametrize("source,hit", [
    ('x = "the huddle is off"', True),
    ('x = f"Huddle: {title}"', True),
    ('x = "huddle " + name', True),
    ('x = "a " + "huddle" + " b"', True),
    ('x = "huddle " + name + " ok"', True),
    ('x = f"the {kind} list"', False),
    ('x = "task manager " + name', False),
    ('x = "huddle"', False),
    ('def f():\n    """the huddle docstring"""', False),
])
def test_python_strings_are_judged_as_the_sentence_they_join_into(source: str, hit: bool) -> None:
    assert any(is_prose_hit(text) for _, text in scan.string_texts(ast.parse(source), set())) is hit



SEARCH_HINT = re.compile(r"Search tools by ([^.\n]+)\.")
MIN_RENDERED_TEXTS = 500


def render_all(monkeypatch: pytest.MonkeyPatch) -> Iterator[Tuple[str, str]]:
    from src.core.mcp import agent_tool_switches, instructions, tools
    from src.core.mcp.caller import AgentCaller

    for tm, swarm, pack in itertools.product((True, False), repeat=3):
        monkeypatch.setattr(agent_tool_switches, "current", lambda a=tm, b=swarm, c=pack: agent_tool_switches.AgentToolSwitches(huddle=a, swarm=b, pack=c))
        state = f"huddle={tm} swarm={swarm} pack={pack}"
        for scope, channel in itertools.product(("write", "read"), (True, False)):
            caller = AgentCaller("ses_x", "t", "ses_x", scope=scope)
            yield f"guide({state}, scope={scope}, channel={channel})", instructions.guide(caller, channel=channel)
        yield f"guide({state}, None)", instructions.guide(None)
        for definition in tools.tool_definitions(None):
            yield f"tool {definition['name']} ({state})", definition["description"]


@pytest.mark.real_agent_tool_switches
def test_rendered_mcp_text_never_says_huddle(monkeypatch: pytest.MonkeyPatch) -> None:
    seen, hits = 0, []
    for label, text in render_all(monkeypatch):
        seen += 1
        hits += [f"{label}: {line.strip()[:100]}" for line in text.splitlines() if says_huddle(line)]
    assert seen > MIN_RENDERED_TEXTS, f"the render looked at too little: {seen} texts"
    assert not hits, "the old name reaches an agent:\n  " + "\n  ".join(dict.fromkeys(hits))


def search_words(text: str) -> List[str]:
    found = SEARCH_HINT.search(text)
    return [w.strip() for w in re.split(r",| or ", found.group(1)) if w.strip()] if found else []


@pytest.mark.real_agent_tool_switches
def test_every_search_word_in_the_intro_matches_a_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.core.mcp import agent_tool_switches, instructions, tools

    monkeypatch.setattr(agent_tool_switches, "current", lambda: agent_tool_switches.AgentToolSwitches(huddle=True, swarm=True))
    words = search_words(instructions.guide(None))
    assert len(words) >= 4, f"the intro names too few search words: {words}"
    corpus = "\n".join(f"{d['name']} {d['description']}" for d in tools.tool_definitions(None)).lower().replace("_", " ")
    missing = [w for w in words if w.lower().replace("_", " ") not in corpus]
    assert not missing, f"search words that match no tool name or description: {missing}"


@pytest.mark.parametrize("hint,expected", [
    ("x. Search tools by session, crosstalk, nothing like it, swarm or approval.\n", ["session", "crosstalk", "nothing like it", "swarm", "approval"]),
    ("no hint here", []),
])
def test_the_hint_reader_reads_the_sentence(hint: str, expected: List[str]) -> None:
    assert search_words(hint) == expected
