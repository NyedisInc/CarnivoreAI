#!/usr/bin/env python3

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PYTHON = REPO / "venv" / "bin" / "python3"

sys.path.insert(0, str(REPO))
from scripts.lib.changed_paths import ChangedPathsError, changed_paths as _changed_paths  # noqa: E402
from scripts.lib.trunk_remote import TrunkRemoteError, trunk_remote_name  # noqa: E402
from scripts.lib import suite_rerun  # noqa: E402
GATE_TESTS = "tests/python/gate"
SMOKE_LIST = REPO / "tests" / "smoke_files.txt"
FULL_TIER_LIST = REPO / "tests" / "full_tier_files.txt"
RUN_TESTS = REPO / "scripts" / "run-tests.sh"

CLIENT_PREFIXES = ("client/", "web/", "docs/")

FOLDER_RX = re.compile(r"""["'](client|web|docs)["'/]""")

CLIENT_ALLOWLIST_RX = re.compile(r"^(?:tests/[^/]+\.node\.mjs|scripts/verify_[^/]+\.py)$")

FEATURES_DATA_RX = re.compile(r"^features/(?:changes|catalog|capture)/[^/]+\.json$")

FEATURES_MEDIA_RX = re.compile(r"^features/media/[^/]+/[^/]+\.(?:png|webp|gif|svg)$")

BOARDS_DATA_RX = re.compile(r"^design/boards/(?:[^/]+/)?[^/]+$")

BOARDS_TEST = "tests/python/cplugs/reviewboard/test_repo_boards_valid.py"

FEATURES_TEST = "tests/test_features_catalog.py"


def _is_client_eligible(path: str) -> bool:
    return (path.startswith(CLIENT_PREFIXES) or bool(CLIENT_ALLOWLIST_RX.match(path))
            or bool(FEATURES_DATA_RX.match(path)) or bool(FEATURES_MEDIA_RX.match(path)) or bool(BOARDS_DATA_RX.match(path)))


PASS, FAIL, REFUSED = 0, 1, 2
NODE_TIMEOUT_S = 300


class Refusal(Exception):
    pass


def read_list(path: Path) -> list[str]:
    if not path.is_file():
        raise Refusal(f"{path.relative_to(REPO)} is missing")
    entries = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    if not entries:
        raise Refusal(f"{path.relative_to(REPO)} lists nothing")
    missing = [e for e in entries if not (REPO / e).is_file()]
    if missing:
        raise Refusal(f"{path.relative_to(REPO)} names missing file(s): {missing}")
    return entries


def changed_paths(repo: Path, base: str) -> list[str]:
    try:
        return _changed_paths(repo, base)
    except ChangedPathsError as exc:
        raise Refusal(str(exc)) from exc


def route(paths: list[str]) -> str:
    if paths and all(_is_client_eligible(p) for p in paths):
        return "client"
    return "full"


def route_reason(paths: list[str], tier: str) -> str:
    if not paths:
        return "no changed path (an empty diff always runs the full suite)"
    if tier == "full":
        blockers = [p for p in paths if not _is_client_eligible(p)]
        return (f"{len(blockers)} changed path(s) outside client/, web/, docs/ "
                f"and the tests/*.node.mjs / scripts/verify_*.py / "
                f"features/changes|catalog|capture|media allowlist, e.g. {blockers[0]}")
    allowlisted = [p for p in paths if not p.startswith(CLIENT_PREFIXES)]
    if allowlisted:
        return (f"every changed path is under client/, web/, docs/ or the "
                f"tests/*.node.mjs / scripts/verify_*.py / "
                f"features/changes|catalog|capture|media allowlist "
                f"({len(allowlisted)} allowlisted path(s), issues #700/#886/#891)")
    return "every changed path is under client/, web/ or docs/"


def client_python_selection(repo: Path, paths: list[str], exclude: set[str]) -> list[str]:
    names = {Path(p).name for p in paths}
    selected = []
    for test in sorted((repo / "tests").rglob("test_*.py")):
        rel = test.relative_to(repo).as_posix()
        if rel in exclude:
            continue
        text = test.read_text(encoding="utf-8", errors="replace")
        if FOLDER_RX.search(text) or any(n in text for n in names):
            selected.append(rel)
    if (any(FEATURES_DATA_RX.match(p) or FEATURES_MEDIA_RX.match(p) for p in paths)
            and FEATURES_TEST not in exclude and FEATURES_TEST not in selected
            and (repo / FEATURES_TEST).is_file()):
        selected.append(FEATURES_TEST)
    if (any(BOARDS_DATA_RX.match(p) for p in paths)
            and BOARDS_TEST not in exclude and BOARDS_TEST not in selected
            and (repo / BOARDS_TEST).is_file()):
        selected.append(BOARDS_TEST)
    return selected


def serial_only_files() -> list[str]:
    text = RUN_TESTS.read_text(encoding="utf-8")
    block = re.search(r"^SERIAL_ONLY=\((.*?)^\)", text, re.S | re.M)
    files = re.findall(r'"(tests/[^"]+\.py)"', block.group(1)) if block else []
    if not files:
        raise Refusal("could not read SERIAL_ONLY out of scripts/run-tests.sh")
    return files


def _tests_per_file(junit: Path, files: list[str]) -> dict[str, int]:
    counts = dict.fromkeys(files, 0)
    modules = {f: f[:-3].replace("/", ".") for f in files}
    for case in ET.parse(junit).iter("testcase"):
        cls = case.get("classname", "")
        for f, mod in modules.items():
            if cls == mod or cls.startswith(mod + "."):
                counts[f] += 1
                break
    return counts


_FAILED_LINE = re.compile(r"^(?:FAILED|ERROR) (\S+)")


def rerun_failed_once(label: str, ids: list[str], cwd: Path = REPO, cap: int = suite_rerun.DEFAULT_CAP,
                      run_one=None) -> int:
    if len(ids) > cap:
        print(f"{label}: {len(ids)} failing ids is over the cap of {cap}; RED, no rerun", flush=True)
        return FAIL
    out = suite_rerun.rerun_ids(ids, cap, run_one or suite_rerun.make_runner(suite_rerun.DEFAULT_TIMEOUT, str(cwd)))
    for i in out.flakes:
        print(f"{label}: FLAKE (failed, then passed alone): {i}", flush=True)
    for i in out.real:
        print(f"{label}: still FAILING alone: {i}", flush=True)
    return FAIL if out.real else PASS


def run_pytest(label: str, files: list[str], workers: int, marker: str | None = None,
               must_collect: list[str] | None = None, rerun_once: bool = False) -> int:
    if not files:
        raise Refusal(f"{label}: empty selection")
    with tempfile.TemporaryDirectory(prefix="tier_") as tmp:
        junit = Path(tmp) / "junit.xml"
        cmd = [str(PYTHON), "-m", "pytest", "-q", f"--junitxml={junit}"]
        if rerun_once:
            cmd += ["-rfE"]
        if workers:
            cmd += ["-n", str(workers)]
        if marker:
            cmd += ["-m", marker]
        print(f"== {label}: {len(files)} file(s)" + (f" at {workers} workers" if workers else ", serially"), flush=True)
        failed_ids: list[str] = []
        if rerun_once:
            proc = subprocess.Popen(cmd + files, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in proc.stdout:
                print(line, end="", flush=True)
                if (m := _FAILED_LINE.match(line)):
                    failed_ids.append(m.group(1))
            rc = proc.wait()
        else:
            rc = subprocess.run(cmd + files, cwd=REPO).returncode
        if rc == 5 or not junit.is_file():
            print(f"{label}: collected zero tests, a refusal rather than a pass", file=sys.stderr)
            return REFUSED
        empty = [f for f, n in _tests_per_file(junit, must_collect if must_collect is not None else files).items() if n == 0]
    if empty:
        print(f"{label}: these files collected zero tests: {empty}", file=sys.stderr)
        return REFUSED
    if rerun_once and rc == 1 and failed_ids:
        return rerun_failed_once(label, list(dict.fromkeys(failed_ids)))
    return PASS if rc == 0 else FAIL if rc == 1 else REFUSED


def run_gate_script(module: str) -> int:
    print(f"== {module}", flush=True)
    rc = subprocess.run([str(PYTHON), "-m", module], cwd=REPO).returncode
    return rc if rc in (PASS, FAIL) else REFUSED


def run_features_check() -> int:
    print("== feature catalog: python3 scripts/features.py check", flush=True)
    rc = subprocess.run(["python3", str(REPO / "scripts" / "features.py"), "check"], cwd=REPO).returncode
    return {0: PASS, 1: FAIL}.get(rc, REFUSED)


def run_vitest() -> int:
    if not (REPO / "web" / "node_modules").exists():
        raise Refusal("web/node_modules is missing, so vitest cannot run")
    print("== vitest: npm run test in web/", flush=True)
    rc = subprocess.run(["npm", "run", "test"], cwd=REPO / "web").returncode
    return PASS if rc == 0 else FAIL


def run_node_scripts(workers: int) -> int:
    scripts = sorted((REPO / "tests").rglob("*.node.mjs"))
    if not scripts:
        raise Refusal("no tests/**/*.node.mjs scripts found")
    sys.path.insert(0, str(REPO))
    from tests.helpers.built_bundle import node_command

    print(f"== node scripts: {len(scripts)} at {workers} at a time", flush=True)

    def one(script: Path, command: list[str]) -> tuple[str, int, str]:
        try:
            done = subprocess.run(command, cwd=REPO, capture_output=True,
                                  text=True, timeout=NODE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return script.name, -1, f"timed out after {NODE_TIMEOUT_S} s"
        return script.name, done.returncode, (done.stdout + done.stderr)[-600:]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, scripts, map(node_command, scripts)))
    failed = [r for r in results if r[1] != 0]
    for name, rc, tail in failed:
        print(f"node script FAILED: {name} (exit {rc})\n{tail}", file=sys.stderr)
    skipped = [(name, tail.split("SKIP-FILE:", 1)[1].strip()) for name, rc, tail in results if rc == 0 and "SKIP-FILE:" in tail]
    for name, reason in skipped:
        print(f"node script SKIPPED, not a pass: {name}: {reason}", flush=True)
    print(f"node scripts: {len(results) - len(failed) - len(skipped)} passed, {len(skipped)} skipped, {len(failed)} failed", flush=True)
    return FAIL if failed else PASS


def _combine(codes: list[int]) -> int:
    return FAIL if FAIL in codes else REFUSED if REFUSED in codes else PASS


def main(argv: list[str]) -> int:
    workers = int(os.environ.get("CLOUDE_TEST_WORKERS", "6"))
    if not PYTHON.is_file():
        raise Refusal(f"{PYTHON} is missing; the system python3 has no pytest")
    smoke = read_list(SMOKE_LIST)
    full_tier = read_list(FULL_TIER_LIST)
    if "--smoke" in argv:
        tier, paths = "smoke", []
        print("run_test_tier: --smoke -> smoke tier only", flush=True)
    elif "--gate" in argv:
        tier, paths = "gate", []
        print("run_test_tier: --gate -> smoke, then the 1.0 gate matrix (#1946)", flush=True)
    else:
        base = os.environ.get("CLOUDE_TIER_BASE")
        if not base:
            try:
                base = f"{trunk_remote_name(REPO)}/master"
            except TrunkRemoteError as exc:
                raise Refusal(str(exc)) from exc
        paths = changed_paths(REPO, base)
        tier = route(paths)
        print(f"run_test_tier: {len(paths)} changed path(s) against {base} -> {tier} tier "
              f"({route_reason(paths, tier)})", flush=True)
    for p in paths[:40]:
        print(f"  {p}")
    selection: list[str] = []
    if tier == "client":
        selection = client_python_selection(REPO, paths, set(smoke))
        print(f"  client python selection: {len(selection)} file(s)")
    if "--plan" in argv:
        for f in selection:
            print(f"    {f}")
        return PASS

    stages: list[tuple[str, int, float]] = []

    def stage(name: str, fn, *args, **kwargs) -> int:
        start = time.monotonic()
        try:
            rc = fn(*args, **kwargs)
        except Refusal as exc:
            print(f"{name}: COULD NOT DETERMINE: {exc}", file=sys.stderr)
            rc = REFUSED
        stages.append((name, rc, time.monotonic() - start))
        return rc

    def full_suite() -> int:
        print("== full suite: scripts/run-tests.sh", flush=True)
        rc = subprocess.run(["bash", str(RUN_TESTS)], cwd=REPO).returncode
        return {0: PASS, 1: FAIL}.get(rc, REFUSED)

    def full_suite_green_here() -> bool:
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO, capture_output=True, text=True)
        if dirty.returncode != 0 or dirty.stdout.strip():
            return False
        return subprocess.run(["bash", str(REPO / "scripts" / "full-suite-master.sh"), "--is-green", "HEAD"],
                              cwd=REPO, capture_output=True).returncode == 0

    smoke_rc = stage("smoke", run_pytest, "smoke", smoke, workers, rerun_once=True)
    stage("feature catalog", run_features_check)
    if smoke_rc == PASS and tier == "full":
        stage("full suite", full_suite)
    elif smoke_rc == PASS and tier == "gate":
        if full_suite_green_here():
            print("== gate matrix: skipped, the full suite was green at this sha and already ran tests/python/gate", flush=True)
        else:
            stage("gate matrix", run_pytest, "gate matrix", [GATE_TESTS], workers, must_collect=[])
        stage("clean room", run_gate_script, "scripts.gate.clean_room")
        stage("default state", run_gate_script, "scripts.gate.default_state")
        stage("field installs", run_gate_script, "scripts.gate.field_installs")
    elif smoke_rc == PASS and tier == "client":
        serial = set(serial_only_files())
        parallel = [f for f in selection if f not in serial]
        late = [f for f in selection if f in serial]
        stage("client python", run_pytest, "client python", parallel, workers,
              marker="not full_tier",
              must_collect=[f for f in parallel if f not in full_tier])
        stage("vitest", run_vitest)
        stage("node scripts", run_node_scripts, workers)
        if late:
            stage("client python, serial files", run_pytest,
                  "client python, serial files", late, 0, marker="not full_tier",
                  must_collect=[f for f in late if f not in full_tier])

    verdict = _combine([rc for _, rc, _ in stages])
    print()
    for name, rc, secs in stages:
        print(f"  {name:<30} {['PASS', 'FAIL', 'COULD NOT DETERMINE'][rc]:<20} {secs:6.1f} s")
    word = ["PASS", "FAIL", "COULD NOT DETERMINE"][verdict]
    sys.stdout.flush()
    print(f"run_test_tier: {word} ({tier} tier)", file=sys.stderr if verdict else sys.stdout)
    return verdict


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Refusal as exc:
        print(f"run_test_tier: COULD NOT DETERMINE: {exc}", file=sys.stderr)
        sys.exit(REFUSED)
