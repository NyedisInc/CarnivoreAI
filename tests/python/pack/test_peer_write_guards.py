
from __future__ import annotations

import asyncio
import base64
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from src.api import pack_migrate_env as env_mod  # noqa: E402
from src.core.crate_format.constants import HOME_STATE  # noqa: E402
from src.core.crate_import import files_place, plugin_data_in, project_files_in, task_files_in  # noqa: E402
from src.core.crate_import.model import Collector  # noqa: E402
from src.core.pack.carry import land, worktree  # noqa: E402
from src.core.pack.migrate import apply, code, plan  # noqa: E402
from src.core.pack.migrate import manifest as manifest_mod  # noqa: E402
from src.core.pack.migrate.receive import MigrateRefused  # noqa: E402
from src.core.pack.send import follow  # noqa: E402
from src.core.pack.transport import repo_guard, tarball  # noqa: E402
from src.core.project_writes import create_project  # noqa: E402
from src.core.swarm import store as swarm_store  # noqa: E402
from src.core.work import folders  # noqa: E402
from tests.python.pack.test_migrate_two_machines import Machine, git, seed, world  # noqa: E402,F401
from tests.python.pack.test_receiver_guards import _archive, _file  # noqa: E402

BARE = {"HEAD": "ref: refs/heads/main\n", "config": "[core]\n\tbare = false\n\tworktree = .\n", "objects/keep": "k", "refs/keep": "k"}


def put(root: Path, files: dict) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def placed(tmp_path: Path, files: dict, slug: str = "alpha") -> str:
    manifest = {"agents": [{"slug": slug}], "agent_files": {rel: base64.b64encode(t.encode()).decode() for rel, t in files.items()}}
    try:
        manifest_mod._agent_file_writes(manifest, str(tmp_path / "root"))
    except manifest_mod.ManifestError as exc:
        return exc.code
    return ""


def test_agent_files_land_only_in_the_shapes_a_sender_ships(tmp_path: Path) -> None:
    root, home = tmp_path / "root", tmp_path / "home"
    (root / ".claude").mkdir(parents=True)
    home.mkdir()
    os.symlink(home, root / "d")
    os.symlink(home, root / ".claude" / "agent-memory")
    for rel in (".git/config", "d/.zshenv", ".claude/agents/beta.md", ".claude/settings.json", ".claude/agent-memory-local/alpha/.GIT/config",
                ".claude/agent-memory/alpha/MEMORY.md", ".claude/agents/../../x"):
        assert placed(tmp_path, {rel: "x"}) == "bad_path", rel
    assert placed(tmp_path, {".claude/agents/x.md": "x"}, slug="../x") == "bad_agent"
    assert placed(tmp_path, {f".claude/agent-memory-local/alpha/{n}": t for n, t in BARE.items()}) == "bare_repo_layout"
    assert placed(tmp_path, {".claude/agents/alpha.md": "x", ".codex/agents/alpha.toml": "x",
                             ".claude/agent-memory-local/alpha/MEMORY.md": "x"}) == ""
    assert list(home.iterdir()) == []


def test_a_bare_repository_layout_is_refused_from_every_channel(tmp_path: Path) -> None:
    def build(tar):
        for rel, text in BARE.items():
            _file(tar, f"deep/er/{rel.upper() if rel == 'HEAD' else rel}", text.encode())

    with pytest.raises(tarball.TarballError) as refused:
        tarball.extract_tarball(_archive(tmp_path, build), str(tmp_path / "dest"), max_bytes=1_000_000)
    assert refused.value.code == "unsafe_archive" and not (tmp_path / "dest").exists()
    assert repo_guard.bare_folders(["x/head", "x/CommonDir"]) == ["x"]
    assert repo_guard.bare_folders(["src/head", "src/refs/a", "objects/b"]) == []

    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    put(repo, {f"sub/{rel}": text for rel, text in BARE.items()})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "planted")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/carnivore/iid-a/heads/main", head)
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    with pytest.raises(code.CodeError) as carried:
        code.checkout_carried(str(repo), "iid-a", "main", head, air_gap=True)
    assert carried.value.code == "bare_repo_layout"
    assert follow.fast_forward(str(repo), "iid-a", busy=False, air_gap=True) == "bare_repo_layout" and not (repo / "sub").exists()

    target = tmp_path / "target"
    put(target, {"pkg/objects/keep": "k", "pkg/refs/keep": "k"})
    with pytest.raises(MigrateRefused) as topped:
        land.apply_files(str(target), _archive(tmp_path, lambda t: _file(t, "pkg/HEAD", b"ref: refs/heads/main\n")))
    assert topped.value.code == "unsafe_archive" and not (target / "pkg" / "HEAD").exists()


def test_a_crate_restores_no_git_file_and_makes_no_bare_repository(tmp_path: Path) -> None:
    rels = [".git/config", "a/.Git/hooks/post-checkout", "lib/HEAD", "lib/objects/keep", "lib/refs/keep", ".gitmodules", "src/app.py"]
    records = [SimpleNamespace(role="project_file", rel=rel, extra={}) for rel in rels]
    col = Collector()
    files, links = project_files_in._placed_files(records, tmp_path / "side", col)
    assert sorted(r.rel for r, _ in files) == [".gitmodules", "lib/objects/keep", "lib/refs/keep", "src/app.py"] and links == []
    assert len(col.warnings) == 3
    out = SimpleNamespace(failed=[])
    assert plugin_data_in._put(None, records[0], tmp_path / "store" / "b" / ".GIT" / "config", tmp_path / "store", out) == "failed"
    assert not (tmp_path / "store").exists() and len(out.failed) == 1
    top = [SimpleNamespace(role="project_file", rel=rel, extra={}) for rel in ("Head", "commondir", "config", "objects/keep", "refs/keep")]
    files, _links = project_files_in._placed_files(top, tmp_path / "side", Collector())
    assert sorted(r.rel for r, _ in files) == ["commondir", "config", "objects/keep", "refs/keep"]
    memory = SimpleNamespace(role="memory", home="claude", rel="projects/-p/memory/.Git/config")
    assert files_place.destination(memory, None, {}, own=True, include_instructions=True) == ("kept_in_crate", None, "off_allowlist")
    task = SimpleNamespace(role="task_file", home=HOME_STATE, rel=f"{folders.FILES_RELS[0]}/1/a/.GIT/config")
    done = task_files_in.place_task_files(SimpleNamespace(files=lambda: [task]), tmp_path / "state", SimpleNamespace(get=lambda *_: 9))
    assert not (tmp_path / "state").exists() and len(done.failed) == 1 and done.failed[0].endswith("git_control")


def test_only_the_approved_project_is_written(world) -> None:
    a, b, current, link = world
    uid = seed(a)
    with closing(a.conn()) as conn:
        source = dict(conn.execute("SELECT * FROM projects WHERE uid = ?", (uid,)).fetchone())
    with closing(b.conn()) as conn:
        victim = create_project(conn, name="victim", path=str(b.projects / "victim"))
        victim_uid = conn.execute("SELECT uid FROM projects WHERE id = ?", (victim["id"],)).fetchone()[0]
    before = dict(b.project(victim_uid))
    env = env_mod.source_env()
    made = asyncio.run(plan.plan_project(env, source, "iid-b", apply.guarded(link(a, b))))
    made.manifest["project"]["uid"] = victim_uid
    with pytest.raises(plan.MigrateError) as refused:
        asyncio.run(apply.apply_project(env, made, link(a, b)))
    assert refused.value.code == "project_mismatch"
    assert dict(b.project(victim_uid)) == before and b.project(uid) is None


def test_rows_of_another_project_are_never_taken_over(tmp_path: Path) -> None:
    machine = Machine(tmp_path, "b", "iid-b")
    with closing(machine.conn()) as conn:
        mine_root, theirs_root = str(machine.projects / "mine"), str(machine.projects / "theirs")
        mine, theirs = create_project(conn, name="mine", path=mine_root), create_project(conn, name="theirs", path=theirs_root)
        swarm_store.create_agent(conn, slug="alpha", rank="project", job="lead", display_name="Alpha", repo_dir=theirs_root, effort="high",
                                 project_id=theirs["id"])
        agent = dict(conn.execute("SELECT * FROM swarm_agents WHERE project_id = ?", (theirs["id"],)).fetchone())
        conn.execute("INSERT INTO sessions (session_uuid, project_id, working_dir, origin, created_at, updated_at) VALUES "
                     "('s-1', ?, ?, 'created', 't', 't')", (theirs["id"], theirs_root))
        conn.commit()
        base = {"project": {}, "company": None, "sessions": [], "agents": [], "agent_files": {}}
        row = conn.execute("SELECT * FROM sessions WHERE session_uuid = 's-1'").fetchone()
        entry = {c: row[c] for c in manifest_mod.SESSION_COLUMNS} | {"working_dir_rel": "."}
        other = {k: v for k, v in agent.items() if k not in manifest_mod._AGENT_SKIP} | {
            "rank": "worker", "source_id": 1, "parent_thread_key": None, "repo_dir_rel": "."}
        for hostile, code_ in (({"sessions": [entry]}, "session_conflict"), ({"agents": [other]}, "agent_conflict")):
            with pytest.raises(manifest_mod.ManifestError) as refused:
                manifest_mod.apply(conn, {**base, **hostile}, project_id=mine["id"], target_root=mine_root, state_dir=machine.state, undo={})
            assert refused.value.code == code_
        assert conn.execute("SELECT project_id FROM sessions WHERE session_uuid = 's-1'").fetchone()[0] == theirs["id"]
        assert conn.execute("SELECT project_id FROM swarm_agents WHERE id = ?", (agent["id"],)).fetchone()[0] == theirs["id"]


def test_a_work_folder_behind_a_link_out_of_the_project_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "src").mkdir(parents=True)
    os.symlink(tmp_path, root / "out")
    os.symlink("src", root / "in")
    assert manifest_mod._under(str(root), "in") == str(root / "in")
    for rel in ("out", "out/deeper"):
        with pytest.raises(manifest_mod.ManifestError):
            manifest_mod._under(str(root), rel)


def test_a_move_with_agent_files_and_an_inside_link_goes_and_comes_back(world) -> None:
    a, b, current, link = world
    uid = seed(a)
    root = a.projects / "trader"
    shipped = {".claude/agents/alpha.md": "definition\n", ".claude/agent-memory-local/alpha/notes/one.md": "memory\n"}
    put(root, shipped)
    put(root, {".gitignore": ".claude/\n", "src/app.py": "x\n"})
    os.symlink("src", root / "lib")
    git(root, "add", ".gitignore", "src", "lib")
    git(root, "commit", "-q", "-m", "link")
    with closing(a.conn()) as conn:
        source = dict(conn.execute("SELECT * FROM projects WHERE uid = ?", (uid,)).fetchone())
    env = env_mod.source_env()
    made = asyncio.run(plan.plan_project(env, source, "iid-b", apply.guarded(link(a, b))))
    asyncio.run(apply.apply_project(env, made, link(a, b)))
    there = Path(b.project(uid)["root"])
    assert {rel: (there / rel).read_text() for rel in shipped} == shipped
    assert os.readlink(there / "lib") == "src"
    status, answer = asyncio.run(link(a, b)("POST", "/federation/pack/migrate/back", json={"op_id": "back-op-0002", "project_uid": uid}))
    assert status == 200, answer
    assert a.project(uid)["pack_state"] == "home" and (root / ".claude/agents/alpha.md").read_text() == "definition\n"


def bare_commit(repo: Path, folder: str) -> tuple:
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    put(repo, {f"{folder}/{rel}": text for rel, text in BARE.items()})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "planted")
    planted = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/carnivore/iid-a/heads/evil", planted)
    git(repo, "reset", "-q", "--hard", base)
    return base, planted


def test_a_sent_branch_name_is_only_ever_a_branch(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base, planted = bare_commit(repo, "x")
    for name in (planted, "refs/carnivore/iid-a/heads/evil", "evil~0", "-f", "@{-1}"):
        with pytest.raises(code.CodeError):
            code.checkout_carried(str(repo), "iid-a", name, base, air_gap=True)
        assert not (repo / "x").exists() and git(repo, "symbolic-ref", "--short", "HEAD") == "main", name
    git(repo, "branch", "planted", planted)
    with pytest.raises(code.CodeError) as refused:
        code.checkout_carried(str(repo), "iid-a", "planted", base, air_gap=True)
    assert refused.value.code == "bare_repo_layout" and not (repo / "x").exists()


def test_two_spellings_of_one_memory_folder_are_judged_as_one(tmp_path: Path) -> None:
    memory_dir = tmp_path / "root" / ".claude" / "agent-memory" / "alpha"
    memory_dir.mkdir(parents=True)
    os.symlink("b", memory_dir / "a")
    split = {"a/HEAD": "x", "b/config": "x", "b/objects/keep": "x", "b/refs/keep": "x"}
    assert placed(tmp_path, {f".claude/agent-memory/alpha/{n}": t for n, t in split.items()}) == "bare_repo_layout"


def test_a_new_unit_or_worktree_folder_cannot_finish_a_bare_repository(tmp_path: Path, monkeypatch) -> None:
    half = {"HEAD": BARE["HEAD"], "config": BARE["config"], "refs/keep": "k"}
    source, target, home = tmp_path / "source", tmp_path / "target", Path(os.path.realpath(tmp_path)) / "home"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    git(source, "commit", "-q", "--allow-empty", "-m", "base")
    head = git(source, "rev-parse", "HEAD")
    git(source, "bundle", "create", str(tmp_path / "unit.bundle"), "main")
    put(target / "z", half)
    unit = {"rel": "z/objects", "branch": "main", "head": head, "commits": True, "wip": None, "remote": None}
    with pytest.raises(MigrateRefused) as repo_refused:
        land.apply_repo(str(target), "iid-a", unit, str(tmp_path / "unit.bundle"), "refs/carnivore-wip/o/z", air_gap=True)
    assert repo_refused.value.code == "bare_repo_layout" and not (target / "z" / "objects").exists()

    put(home / "z", half)
    git(target, "clone", "-q", str(source), "r")
    monkeypatch.setattr(worktree, "home_dir", lambda: str(home))
    outside = {"rel": "r", "head": head, "branch": "art", "home_rel": "z/objects", "src": "/s/wt", "wip": None}
    with pytest.raises(MigrateRefused) as tree_refused:
        worktree.apply_worktree(str(target), outside, None, "refs/carnivore-wip/o/wt", str(tmp_path / "wtroot"), air_gap=True)
    assert tree_refused.value.code == "bare_repo_layout" and not (home / "z" / "objects").exists()


def test_a_worktree_in_a_dot_folder_is_found_again_and_never_made_there(tmp_path: Path, monkeypatch) -> None:
    root, home = tmp_path / "root", Path(os.path.realpath(tmp_path)) / "home"
    repo, kept = root / "r", home / ".codex" / "worktrees" / "art"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "worktree", "add", "-q", "-b", "art", str(kept))
    monkeypatch.setattr(worktree, "home_dir", lambda: str(home))

    def land_it(branch: str, home_rel: str) -> str:
        unit = {"rel": "r", "head": head, "branch": branch, "home_rel": home_rel, "src": "/s/wt", "wip": None}
        return worktree.apply_worktree(str(root), unit, None, "refs/carnivore-wip/o/wt", str(tmp_path / "wtroot"), air_gap=True)["path"]

    assert land_it("art", ".codex/worktrees/art") == str(kept)
    assert land_it("art", "dev-worktrees/r/art") == str(kept) and not (home / "dev-worktrees").exists()
    made = land_it("other", ".config/startup")
    assert made.startswith(os.path.realpath(tmp_path / "wtroot")) and not (home / ".config").exists()
