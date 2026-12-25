from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from structlog.testing import capture_logs

from scripts.release import bump_records
from scripts.release.public import export
from src.core.web_bundle import inputs, notice
from tests.helpers import built_bundle

REPO = Path(__file__).resolve().parents[3]
REFRESH = REPO / "scripts/refresh-local-install.sh"
NPM = """#!/bin/bash
echo "$1" >> "$HOME/npm-calls"
[ "$1" = ci ] && { mkdir -p node_modules; exit 0; }
[ -z "$FAKE_NPM_FAIL" ] || exit 1
python3 ../src/core/web_bundle/inputs.py begin && mkdir -p ../client/dist && cat src/*.ts > ../client/dist/app.js \\
  && touch ../client/dist/app.css && { [ ! -f src/page.txt ] || cp src/page.txt ../client/dist/page.js; } && python3 ../src/core/web_bundle/inputs.py finish
"""
NO_EVAL = 'from pathlib import Path\n\n\ndef test_no_eval():\n    assert "eval(" not in Path("client/dist/app.js").read_text()\n'


class Checkout:

    def __init__(self, root: Path) -> None:
        self.root, self.repo = root, root / "repo"
        (root / "bin").mkdir(parents=True)
        for name, body in (("npm", NPM), ("node", "#!/bin/sh\n")):
            (root / "bin" / name).write_text(body)
            (root / "bin" / name).chmod(0o755)
        self.env = {
            "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}", "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_COMMITTER_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_EMAIL": "t@example.invalid", "CARNIVORE_GATE_PYTHON": sys.executable,
        }
        self.run("git", "init", "-q", "-b", "master", str(self.repo), cwd=root)
        for rel in ("scripts/lib/web_bundle.py", "src/core/web_bundle/inputs.py"):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, self.repo / rel)
        self.commit({"web/package.json": "{}", "web/package-lock.json": "1", "web/src/a.ts": "one\n", "src/server.py": "x = 1\n",
                     "client/index.html": "<p>", ".gitignore": "node_modules/\n", "tests/test_no_remote_assets.py": NO_EVAL})

    def run(self, *args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(args, cwd=cwd or self.repo, env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def commit(self, files: dict[str, str]) -> str:
        for rel, body in files.items():
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(body)
        self.run("git", "add", "-A")
        assert self.run("git", "commit", "-qm", "c").returncode == 0
        return self.run("git", "rev-parse", "HEAD").stdout.strip()

    def build(self, **env: str) -> subprocess.CompletedProcess:
        return self.run(sys.executable, "scripts/lib/web_bundle.py", "build", "--repo", str(self.repo), **env)

    def npm_build(self, source: str) -> None:
        (self.repo / "web/src/a.ts").write_text(source)
        (self.repo / "web/node_modules").mkdir(exist_ok=True)
        assert self.run("npm", "run", "build", cwd=self.repo / "web").returncode == 0

    def npm_calls(self) -> list[str]:
        log = self.root / "npm-calls"
        calls = log.read_text().split() if log.exists() else []
        log.unlink(missing_ok=True)
        return calls


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    return Checkout(tmp_path)


NOT_READ_BY_THE_BUILD = {
    ".": "the repository root, in fixtures that vitest runs",
    "client/dist": "output", "client/dist/widget-lab": "output", "client/widget-harness-build": "output",
    "hosted/catalog/admin/dist": "output of the admin page build", "hosted/catalog_index/site/browse": "output of the public catalog page",
    "client/fonts": "copied by the public catalog page's own build, never by `npm run build`",
}


def test_every_file_the_front_end_sources_name_outside_web_is_an_input() -> None:
    tracked = subprocess.run(["git", "ls-files", "-z", "web"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split("\0")
    named: dict[str, str] = {}
    for rel in tracked:
        if not re.search(r"\.(ts|js|mjs|cjs|svelte|css|json)$", rel) or re.search(r"\.test\.|/__tests__/|/tests?/|test-", rel):
            continue
        for quoted in re.findall(r"""['"`(]((?:\./)?\.\./[^'"`)\s$]*)""", (REPO / rel).read_text(encoding="utf-8")):
            named[os.path.normpath(os.path.join(os.path.dirname(rel), quoted.split("?")[0]))] = rel
    outside = {path: rel for path, rel in named.items() if not path.startswith("web/") and path != "web"}
    assert len(outside) > 50, "the scan found almost nothing, so it proves nothing"
    unlisted = {path: rel for path, rel in outside.items() if not inputs.is_input(path) and path not in NOT_READ_BY_THE_BUILD}
    assert not unlisted, f"add these to src/core/web_bundle/inputs.py, or a change there will not rebuild the front end: {unlisted}"


def test_what_a_tool_leaves_beside_the_sources_does_not_make_the_front_end_old(checkout: Checkout) -> None:
    checkout.commit({".gitignore": "node_modules/\n.prompt_history/\n"})
    before = inputs.digest(checkout.repo)
    for folder in ("web", "web/src", "src"):
        (checkout.repo / folder / ".prompt_history").mkdir()
        (checkout.repo / folder / ".prompt_history/prompts-1.txt").write_text("words")
    assert checkout.run("git", "status", "--porcelain").stdout == "" and inputs.digest(checkout.repo) == before
    (checkout.repo / "web/src/b.ts").write_text("a new source")
    assert inputs.digest(checkout.repo) != before


def test_only_a_change_that_feeds_the_front_end_builds_it_and_only_a_lock_change_installs(checkout: Checkout) -> None:
    first = checkout.build()
    assert first.returncode == 0, first.stderr
    kept = Path(first.stdout.strip())
    assert (kept / "app.js").read_text() == "one\n" and checkout.npm_calls() == ["ci", "run"]
    checkout.commit({"src/server.py": "x = 2\n", "docs/a.md": "words"})
    assert checkout.build().returncode == 0 and checkout.npm_calls() == []
    checkout.commit({"web/src/a.ts": "two\n"})
    assert checkout.build().returncode == 0 and checkout.npm_calls() == ["run"]
    assert (kept / "app.js").read_text() == "two\n"
    checkout.commit({"web/package-lock.json": "2"})
    assert checkout.build().returncode == 0 and checkout.npm_calls() == ["ci", "run"]


def test_a_failed_build_is_an_error_and_never_passes_for_the_new_front_end(checkout: Checkout) -> None:
    kept = Path(checkout.build().stdout.strip())
    checkout.commit({"web/src/a.ts": "two\n"})
    failed = checkout.build(FAKE_NPM_FAIL="1")
    assert failed.returncode == 1 and failed.stdout == "" and "did not build" in failed.stderr
    assert (kept / "app.js").read_text() == "one\n" and inputs.recorded(kept) != inputs.digest(checkout.repo)
    assert checkout.build().returncode == 0 and (kept / "app.js").read_text() == "two\n"


def test_a_bundle_the_gate_would_refuse_is_never_handed_out(checkout: Checkout) -> None:
    kept = Path(checkout.build().stdout.strip())
    checkout.commit({"web/src/a.ts": "eval(src)\n"})
    refused = checkout.build()
    assert refused.returncode == 1 and refused.stdout == "" and "refused the built front end" in refused.stderr
    assert checkout.build(CARNIVORE_GATE_PYTHON="").returncode == 2, "no pytest at all must not count as a pass"
    assert (kept / "app.js").read_text() == "one\n"


def test_the_landing_script_can_take_the_lock_on_any_python(checkout: Checkout) -> None:
    own = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "caller.own", "GIT_CONFIG_VALUE_0": "kept"}
    pythons = [p for p in ("/usr/bin/python3", sys.executable) if Path(p).exists()]
    for python in pythons:
        done = checkout.run(python, "scripts/lib/web_bundle.py", "lock", "--repo", str(checkout.repo), "--",
                            "git", "config", "--get-regexp", "^(gc|maintenance|caller)[.]", **own)
        assert (done.returncode, done.stdout) == (0, "caller.own kept\ngc.auto 0\nmaintenance.auto false\n"), f"{python}: {done.stderr}"


def test_a_run_killed_inside_git_does_not_block_the_next_one(checkout: Checkout) -> None:
    assert checkout.build().returncode == 0
    tree = checkout.root / "dev-worktrees/repo/.dist-build/tree"
    Path(checkout.run("git", "rev-parse", "--path-format=absolute", "--git-path", "index.lock", cwd=tree).stdout.strip()).touch()
    checkout.commit({"web/src/a.ts": "two\n"})
    done = checkout.build()
    assert done.returncode == 0, done.stderr


def test_a_source_edited_during_the_build_leaves_the_bundle_unrecorded(checkout: Checkout) -> None:
    (checkout.repo / "web/node_modules").mkdir()
    (checkout.repo / "client/dist").mkdir()
    for name in ("app.js", "app.css"):
        (checkout.repo / "client/dist" / name).write_text("built")
    inputs.begin(checkout.repo)
    (checkout.repo / "web/src/a.ts").write_text("typed meanwhile\n")
    assert inputs.finish(checkout.repo) is False
    assert inputs.state(checkout.repo) == inputs.STALE


@pytest.mark.parametrize("replaced", ("app.js", "chunk-Board.js"))
def test_built_files_put_back_with_plain_git_are_not_taken_for_the_build_they_replaced(checkout: Checkout, replaced: str) -> None:
    checkout.commit({"client/dist/app.js": "one\n", "client/dist/app.css": "", f"client/dist/{replaced}": "last version\n"})
    checkout.npm_build("one\n")
    (checkout.repo / "client/dist" / replaced).write_text("new\n")
    inputs.record(checkout.repo, inputs.digest(checkout.repo))

    def check() -> int:
        return checkout.run(sys.executable, "src/core/web_bundle/inputs.py", "check").returncode

    assert check() == 0
    checkout.run("git", "checkout", "--", "client/dist")
    assert (checkout.repo / "client/dist/inputs.sha256").is_file(), "git took the record along, so this proves nothing"
    assert check() == 1


def _refresh(checkout: Checkout, server: Path, meanwhile: str = ":", **env: str) -> subprocess.CompletedProcess:
    text = REFRESH.read_text()
    steps = [re.search(rf"^{name}\(\) \{{.*?\}}\n(?=\n)", text, re.M | re.S) for name in ("build_front_end", "ship_front_end", "front_end_diff")]
    assert all(steps), "a front end step of refresh-local-install.sh was renamed"
    built_over = re.search(r'^BUILT_OVER=.*$', text, re.M)
    prog = "\n".join(['set -uo pipefail; log() { :; }; fail() { echo "$*" >&2; exit 1; }; BUNDLE=""', built_over.group(0),
                      f'REPO_ROOT="{checkout.repo}"; SERVER_DIR="{server}"; NEW_SHA="$(git rev-parse HEAD)"',
                      *(s.group(0) for s in steps), f"build_front_end; {meanwhile}; ship_front_end"])
    return checkout.run("bash", "-c", prog, **env)


def test_the_refresh_installs_the_build_of_its_commit_or_changes_nothing(checkout: Checkout) -> None:
    server = checkout.root / "server"
    done = _refresh(checkout, server)
    assert done.returncode == 0, done.stderr
    assert (server / "client/dist/app.js").read_text() == "one\n"

    checkout.commit({"web/src/a.ts": "two\n"})
    failed = _refresh(checkout, server, FAKE_NPM_FAIL="1")
    assert failed.returncode == 1 and "nothing was synced or restarted" in failed.stderr
    checkout.run("git", "update-ref", "refs/conformance/last-red", "HEAD")
    refused = _refresh(checkout, server)
    assert refused.returncode == 1 and "red on the top-down gate" in refused.stderr
    assert (server / "client/dist/app.js").read_text() == "one\n"

    checkout.commit({"web/src/a.ts": "fixed\n"})
    checkout.run("git", "update-ref", "refs/conformance/last-green", "HEAD")
    assert _refresh(checkout, server).returncode == 0
    assert (server / "client/dist/app.js").read_text() == "fixed\n"


def test_a_build_by_somebody_else_during_the_refresh_is_not_installed(checkout: Checkout) -> None:
    server, kept = checkout.root / "server", checkout.root / "dev-worktrees/repo/.dist-build/dist/app.js"
    done = _refresh(checkout, server, meanwhile=f"echo another commit > '{kept}'")
    assert done.returncode == 0 and kept.read_text() == "another commit\n", done.stderr
    assert (server / "client/dist/app.js").read_text() == "one\n"


def _start(checkout: Checkout, server: Path, sync: str = "syncBundledAssets") -> tuple[str, str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    launch = (f"require({json.dumps(str(REPO / 'macOS/bootstrap.js'))}).{sync}("
              f"{json.dumps({'serverDir': str(server), 'bundleResourcesDir': str(checkout.repo), 'isPackaged': True})})")
    done = subprocess.run([node, "-e", launch], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return (server / "client/dist/app.js").read_text(), done.stderr


def test_a_launch_from_the_checkout_keeps_the_front_end_the_refresh_installed(checkout: Checkout) -> None:
    server = checkout.root / "server"
    assert _refresh(checkout, server).returncode == 0
    assert _start(checkout, server)[0] == "one\n", "the launch deleted the installed front end"
    assert (server / "client/index.html").read_text() == "<p>", "the rest of client/ must still be synced"
    checkout.commit({"client/dist/app.js": "a version bump\n", "client/dist/app.css": "", "client/dist/inputs.sha256": "new\n"})
    assert _start(checkout, server)[0] == "a version bump\n", "a newly committed bundle must reach the app"


@pytest.mark.parametrize("cleaned", (True, False), ids=("git-clean-too", "plain-git"))
@pytest.mark.parametrize("built_first", (True, False), ids=("built-then-refreshed", "refreshed-then-built"))
def test_putting_a_local_build_back_does_not_bring_the_last_version_back(checkout: Checkout, built_first: bool, cleaned: bool) -> None:
    server = checkout.root / "server"
    record = {"client/dist/inputs.sha256": "0" * 64} if cleaned else {}
    checkout.commit({"client/dist/app.js": "last version\n", "client/dist/app.css": "", **record})

    if built_first:
        checkout.npm_build("one\n")
    assert _refresh(checkout, server).returncode == 0
    if not built_first:
        checkout.npm_build("mine\n")
    installed = "one\n" if built_first else "mine\n"
    assert _start(checkout, server)[0] == installed
    (checkout.repo / "client/dist/chunk-New.js").write_text("a file the last version did not have")
    checkout.run("git", "restore", "web", "client/dist")
    if cleaned:
        checkout.run("git", "clean", "-fdq", "client/dist")
    assert (checkout.run("git", "status", "--porcelain").stdout == "") is cleaned
    assert (checkout.repo / "client/dist/app.js").read_text() == "last version\n"
    assert _start(checkout, server)[0] == installed and _start(checkout, server)[0] == installed

    (server / "client/dist/app.js").write_text("old screens\n")
    checkout.run("git", "checkout", "-q", "--detach")
    shutil.copy2(REPO / "scripts/refresh_decision.py", checkout.repo / "scripts/refresh_decision.py")
    (server / ".refresh-sha").write_text(checkout.run("git", "rev-parse", "HEAD").stdout)
    for said in ("it is now, no restart", "nothing to refresh: already at"):
        done = checkout.run("bash", str(REFRESH), "--repo-root", str(checkout.repo), "--server-dir", str(server), "--port", "1")
        assert done.returncode == 0 and said in done.stdout, done.stdout + done.stderr
        assert _start(checkout, server)[0] == "one\n"


def test_a_launch_ships_the_newest_local_build_and_no_older_one(checkout: Checkout) -> None:
    server = checkout.root / "server"
    checkout.commit({"client/dist/app.js": "last version\n", "client/dist/app.css": "", "client/dist/chunk.js": "last"})
    for source in ("one\n", "experiment\n"):
        checkout.npm_build(source)
        assert _refresh(checkout, server).returncode == 0
        assert _start(checkout, server)[0] == "one\n", "a build from before the refresh came back"
        for again in ("other\n", source):
            checkout.npm_build(again)
            assert _start(checkout, server)[0] == again, "the newest local build was ignored"
    (checkout.repo / "client/dist/inputs.sha256").unlink()
    (checkout.repo / "client/dist/app.js").write_text("watched\n")
    assert _start(checkout, server)[0] == "watched\n"
    (checkout.repo / "client/dist/app.css").unlink()
    (checkout.repo / "client/dist/app.js").write_text("half\n")
    assert _start(checkout, server)[0] == "watched\n", "a build that is still running, or failed, was shipped"
    (checkout.repo / "client/dist/app.css").write_text("")
    (checkout.repo / "client/dist/chunk.js").chmod(0)
    (checkout.repo / "client/dist/app.js").write_text("last version\n")
    kept, said = _start(checkout, server)
    assert kept == "watched\n" and "keeping the installed one" in said, said


@pytest.mark.parametrize("recorded", (True, False), ids=("after-a-bump", "without-a-record"))
def test_a_put_back_bundle_that_is_the_commits_own_is_shipped(checkout: Checkout, recorded: bool) -> None:
    server = checkout.root / "server"
    checkout.npm_build("one\n")
    if not recorded:
        (checkout.repo / "client/dist/inputs.sha256").unlink()
    checkout.commit({})
    assert _refresh(checkout, server).returncode == 0
    checkout.npm_build("experiment\n")
    assert _start(checkout, server)[0] == "experiment\n"
    checkout.run("git", "restore", "web", "client/dist")
    assert _start(checkout, server)[0] == "one\n"

    checkout.run("git", "clean", "-fdq", "client/dist")
    checkout.commit({"web/src/page.txt": "a page of its own, no other built file changes"})
    assert _refresh(checkout, server).returncode == 0
    checkout.npm_build("experiment\n")
    checkout.run("git", "restore", "web", "client/dist")
    (checkout.repo / "client/dist/page.js").unlink()
    _start(checkout, server)
    assert (server / "client/dist/page.js").is_file(), "the last version, which has no such page, was shipped as the commit's own"


def test_a_launch_with_newer_sources_than_the_installed_front_end_says_so(checkout: Checkout) -> None:
    server = checkout.root / "server"
    assert _refresh(checkout, server).returncode == 0

    def warned() -> bool:
        log = _start(checkout, server, "syncBundledAssetsAsync")[1]
        assert "cannot tell" not in log, log
        return "older than the sources" in log and "scripts/refresh-local-install.sh" in log

    assert warned() is False
    checkout.commit({"web/src/a.ts": "two\n"})
    assert warned() is True and (server / "client/dist/app.js").read_text() == "one\n"
    assert _refresh(checkout, server).returncode == 0
    assert warned() is False


def test_the_bump_commits_the_front_end_alone_and_the_same_way_twice(checkout: Checkout, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in checkout.env.items():
        monkeypatch.setenv(name, value)
    checkout.run("git", "commit", "-q", "--amend", "--no-edit", GIT_COMMITTER_DATE="2020-01-01T00:00:00Z")
    base = checkout.run("git", "rev-parse", "HEAD").stdout.strip()
    shas = []
    for _ in range(2):
        checkout.run("git", "reset", "-q", "--hard", base)
        (checkout.repo / "client/dist").mkdir(exist_ok=True)
        (checkout.repo / "client/dist/app.js").write_text("built\n")
        shas.append(bump_records.commit_bundle(checkout.repo, base))
    assert shas[0] == shas[1] != base
    assert checkout.run("git", "show", "-s", "--format=%cs%as", shas[0]).stdout.strip() == "2020-01-012020-01-01", "not dated by its base"
    assert checkout.run("git", "show", "--format=", "--name-only", shas[0]).stdout.split() == ["client/dist/app.js"]
    assert bump_records.commit_bundle(checkout.repo, shas[0]) == shas[0], "a commit that already carries it gets no second one"
    assert bump_records.tested_commit(checkout.repo, base) == shas[0], "--status must ask about the commit the last attempt tested"
    assert bump_records.tested_commit(checkout.repo, "f" * 40) == "f" * 40 == bump_records.tested_commit(checkout.root / "none", "f" * 40)
    (checkout.repo / "src/server.py").write_text("x = 3\n")
    with pytest.raises(RuntimeError, match="more than client/dist"):
        bump_records.commit_bundle(checkout.repo, shas[0])


def test_the_public_export_never_ships_an_old_front_end(checkout: Checkout, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in checkout.env.items():
        monkeypatch.setenv(name, value)
    out = checkout.root / "out"
    checkout.commit({"client/dist/app.js": "old\n", "client/dist/app.css": "", "client/dist/inputs.sha256": "0" * 64})
    shutil.copytree(checkout.repo / "client", out / "client")
    assert export.ensure_dist(checkout.repo, out) is True
    assert (out / "client/dist/app.js").read_text() == "one\n"
    shutil.rmtree(checkout.repo / "client/dist")
    shutil.copytree(out / "client/dist", checkout.repo / "client/dist")
    assert export.ensure_dist(checkout.repo, out) is False


def test_the_server_says_so_once_when_a_checkout_serves_old_screens(checkout: Checkout) -> None:
    with capture_logs() as logs:
        assert notice.warn_if_old(checkout.repo) is True
        assert notice.warn_if_old(checkout.root / "installed-copy") is False
    assert [line["event"] for line in logs] == ["front_end_older_than_its_sources"]
    assert logs[0]["build_it_with"] == inputs.HOW_TO_BUILD


def test_a_test_that_reads_an_old_front_end_is_skipped_not_green(monkeypatch: pytest.MonkeyPatch) -> None:
    built_file = REPO / "client/dist/app.js"
    for state, skipped in ((inputs.STALE, True), (inputs.FRESH, False)):
        built_bundle.old_bundle_reason.cache_clear()
        monkeypatch.setattr(inputs, "state", lambda root, answer=state: answer)
        try:
            built_file.read_bytes()
            assert not skipped, "an old built file was read by a test that then went green"
        except pytest.skip.Exception as exc:
            assert skipped and inputs.HOW_TO_BUILD in str(exc)
    built_bundle.old_bundle_reason.cache_clear()
    for entry in built_bundle.INDIRECT:
        rel, _, name = entry.partition("::")
        assert f"def {name}(" in (REPO / rel).read_text() if name else (REPO / rel).is_file(), f"{entry} moved; its skip no longer applies"


def test_a_node_test_that_reads_an_old_front_end_is_skipped_however_it_gets_there(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    monkeypatch.setattr(built_bundle, "old_bundle_reason", lambda: "old")
    by_name = tmp_path / "named-import.mjs"
    by_name.write_text(f"import {{ readFile }} from 'node:fs/promises'; await readFile(new URL('file://{REPO}/client/dist/app.js')); process.exit(3);")
    reads = [REPO / f"tests/test_{name}.node.mjs" for name in ("terminal_container_containing_block", "terminal_search_engine",
                                                               "sidebar_group_icon", "csp_no_inline_handlers")]
    other = REPO / "tests/test_sidebar_help.node.mjs"
    for script in (*reads, by_name, other):
        done = subprocess.run(built_bundle.node_command(script), cwd=REPO, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, f"{script.name}: {done.stdout[-500:]}{done.stderr[-500:]}"
        assert ("SKIP-FILE:" in done.stderr and inputs.HOW_TO_BUILD in done.stderr) is (script != other), script.name
    monkeypatch.setattr(built_bundle, "old_bundle_reason", lambda: None)
    assert built_bundle.node_command(other) == ["node", str(other)], "fresh built files need no watching"


def test_a_page_served_an_old_front_end_by_a_thread_is_skipped_too(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    built_bundle.old_bundle_reason.cache_clear()
    monkeypatch.setattr(inputs, "state", lambda root: inputs.STALE)
    here, hooks = request.node.nodeid.partition("::")[0], request.config.hook
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(REPO / "client")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/dist/app.css", timeout=10) as answer:
            assert len(answer.read()) > 1000
        assert here in built_bundle._served_old
        with pytest.raises(pytest.skip.Exception, match="npm run build"):
            built_bundle.pytest_runtest_setup(request.node)
        for when, outcome, expected in (("call", "failed", "skipped"), ("call", "passed", "skipped"), ("setup", "failed", "skipped"),
                                        ("setup", "passed", "passed")):
            report = SimpleNamespace(when=when, outcome=outcome, failed=outcome == "failed", passed=outcome == "passed", longrepr=None)
            hook = built_bundle.pytest_runtest_makereport(request.node)
            next(hook)
            with pytest.raises(StopIteration):
                hook.send(SimpleNamespace(get_result=lambda answer=report: answer))
            assert report.outcome == expected, (when, outcome)
    finally:
        server.shutdown()
        server.server_close()
        built_bundle._served_old.pop(here, None)
        built_bundle.old_bundle_reason.cache_clear()
    for name in ("pytest_runtest_setup", "pytest_runtest_makereport"):
        registered = [impl.function for impl in getattr(hooks, name).get_hookimpls()]
        assert getattr(built_bundle, name) in registered, f"tests/conftest.py no longer registers {name}"
