
from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

from scripts.maintenance import huddle_rename_rules as rules
from tests.python.naming import huddle_scan as scan
from tests.python.naming import test_no_user_facing_huddle as guard
from tests.python.naming.huddle_scan import ScanError

BASELINE_REL = "tests/fixtures/huddle_code_names_baseline.json"
SCAN_SKIP_ALLOWED: Tuple[str, ...] = (
    "tests/python/naming/test_huddle_code_name_cap.py",
    "tests/fixtures/huddle_code_names_baseline.json",
)

Counts = Dict[str, int]


class StaleBaselineWarning(UserWarning):
    pass


def measure(root: Path, paths: List[str]) -> Tuple[int, Counts]:
    if not root.is_dir():
        raise ScanError(f"scan root {root} is not a directory")
    if not paths:
        raise ScanError("no files to scan")
    read, counts = 0, {}
    for path in paths:
        if path in SCAN_SKIP_ALLOWED:
            continue
        text = scan.read_text(root, path, rules.MAX_TEXT_BYTES, strict=False)
        read += bool(text)
        n = guard.code_name_count(path) + sum(guard.code_name_count(line) for line in text.splitlines())
        if n:
            counts[path] = n
    return read, counts


def load_baseline(path: Path) -> Counts:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScanError(f"{path} is missing or not JSON: {exc}") from exc
    if not isinstance(doc, dict) or not all(isinstance(k, str) and type(v) is int and v > 0 for k, v in doc.items()):
        raise ScanError(f"{path} must be a flat {{file: positive int}} object")
    return doc


def compare(measured: Counts, baseline: Counts) -> Tuple[List[str], List[str]]:
    failures, lower = [], []
    for path, n in sorted(measured.items()):
        if path not in baseline:
            failures.append(f"{path}: {n} code names, no baseline row (new; rename them, or move a renamed file's row here)")
        elif n > baseline[path]:
            failures.append(f"{path}: {n} code names, baseline {baseline[path]} (raised; never raise a row)")
        elif n < baseline[path]:
            lower.append(f"{path}: {baseline[path]} -> {n}")
    failures += [f"{path}: baseline {n}, now 0 or gone (stale; remove the row)" for path, n in sorted(baseline.items()) if path not in measured]
    return failures, lower


def lowered(measured: Counts, baseline: Counts) -> Counts:
    return {path: min(n, measured[path]) for path, n in sorted(baseline.items()) if measured.get(path)}


def check(root: Path, paths: List[str], baseline_path: Path) -> List[str]:
    read, measured = measure(root, paths)
    if read < guard.MIN_SCANNED_FILES:
        raise ScanError(f"scope scanned too little: {read} files (floor {guard.MIN_SCANNED_FILES})")
    failures, lower = compare(measured, load_baseline(baseline_path))
    if lower:
        warnings.warn(StaleBaselineWarning(f"{len(lower)} rows can be lowered in {BASELINE_REL} (run with --lower):\n  " + "\n  ".join(lower[:20])))
    return failures


def test_code_names_only_go_down_file_by_file() -> None:
    failures = check(guard.REPO_ROOT, guard.tracked_files(), guard.REPO_ROOT / BASELINE_REL)
    assert not failures, f"huddle code names ({BASELINE_REL}):\n  " + "\n  ".join(failures[:40])


def test_the_ratchet_police_read_the_skip_list_and_the_baseline() -> None:
    from scripts.design.ratchet_reading import BASELINES, CODENAME_JSON, KNOWN_SHAPED, ratchets_in_known, ratchets_in_source

    me = "tests/python/naming/test_huddle_code_name_cap.py"
    assert ratchets_in_source(me, Path(__file__).read_text(encoding="utf-8")) == {f"{me}:SCAN_SKIP_ALLOWED#entries": len(SCAN_SKIP_ALLOWED)}
    assert BASELINE_REL in SCAN_SKIP_ALLOWED, "the baseline spells every path it holds, so it is never scanned"
    assert CODENAME_JSON == BASELINE_REL and CODENAME_JSON in BASELINES and CODENAME_JSON in KNOWN_SHAPED
    rows = ratchets_in_known(CODENAME_JSON, '{"a.ts": 4}')
    assert rows == {f"{BASELINES[CODENAME_JSON]}:a.ts": 4}
    listed = (guard.REPO_ROOT / "scripts/design/top_down_files.txt").read_text(encoding="utf-8").split()
    assert me in listed, "the ratchet police only read files listed in top_down_files.txt"




def _tree(tmp_path: Path, files: Dict[str, str], baseline: Counts, filler: int) -> Tuple[List[str], Path]:
    for rel, text in {**files, **{f"pad/f{i}.ts": "export const x = 1\n" for i in range(filler)}}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    (tmp_path / "base.json").write_text(json.dumps(baseline), encoding="utf-8")
    return sorted([*files, *(f"pad/f{i}.ts" for i in range(filler))]), tmp_path / "base.json"


@pytest.fixture
def small_floor(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(guard, "MIN_SCANNED_FILES", 3)
    return 3


@pytest.mark.parametrize("files,baseline,red", [
    ({"a.ts": "const huddleThing = 1\n"}, {}, "no baseline row"),
    ({"a.ts": "huddle(); huddle()\n"}, {"a.ts": 1}, "raised"),
    ({"a.ts": "const x = 1\n"}, {"a.ts": 1}, "stale"),
    ({"b/huddle-model.ts": "const x = 1\n"}, {}, "no baseline row"),
])
def test_a_planted_code_name_goes_red(tmp_path: Path, small_floor: int, files: Dict[str, str], baseline: Counts, red: str) -> None:
    paths, base = _tree(tmp_path, files, baseline, small_floor)
    failures = check(tmp_path, paths, base)
    assert failures and red in failures[0], failures


def test_kept_names_and_a_lower_count_stay_green(tmp_path: Path, small_floor: int) -> None:
    files = {"a.ts": "fetch('/cplugs/huddle/lists'); huddle()\n", "c.ts": "const x = 1\n"}
    paths, base = _tree(tmp_path, files, {"a.ts": 3}, small_floor)
    with pytest.warns(StaleBaselineWarning, match="a.ts: 3 -> 1"):
        assert check(tmp_path, paths, base) == []
    assert lowered(measure(tmp_path, paths)[1], load_baseline(base)) == {"a.ts": 1}


def test_a_scan_of_nothing_fails_closed(tmp_path: Path, small_floor: int) -> None:
    paths, base = _tree(tmp_path, {"a.ts": "huddle()\n"}, {"a.ts": 1}, small_floor)
    with pytest.raises(ScanError):
        check(tmp_path / "gone", paths, base)
    with pytest.raises(ScanError):
        check(tmp_path, [], base)
    with pytest.raises(ScanError):
        check(tmp_path, paths[:2], base)
    with pytest.raises(ScanError):
        check(tmp_path, paths, tmp_path / "missing.json")
    (tmp_path / "bad.json").write_text('{"a.ts": 0}', encoding="utf-8")
    with pytest.raises(ScanError):
        check(tmp_path, paths, tmp_path / "bad.json")


def main(argv: List[str]) -> int:
    if argv != ["--lower"]:
        print("usage: python3 -m tests.python.naming.test_huddle_code_name_cap --lower", file=sys.stderr)
        return 2
    path = guard.REPO_ROOT / BASELINE_REL
    before = load_baseline(path)
    after = lowered(measure(guard.REPO_ROOT, guard.tracked_files())[1], before)
    path.write_text(json.dumps(after, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{BASELINE_REL}: {len(before)} -> {len(after)} files, {sum(before.values())} -> {sum(after.values())} code names")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
