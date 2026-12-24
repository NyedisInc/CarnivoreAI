
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional

import pytest
from fastapi import HTTPException

from src.api import crosstalk_peer_routes as routes
from src.api import session_crud_routes
from src.core.crosstalk import peer_create, spawn_peer_folder
from src.core.db import connect, db_path_for
from src.core.db_migration import ensure_db_migrated
from src.core.mcp import pack_jobs_tools
from src.core.pack.jobs import land, snapshot, view
from src.core.pack.jobs.types import JobError, JobRecord, JobState, LandResult
from src.core.pack.machines.restrictions import Restrictions
from src.models.session_requests import CreateSessionRequest
from tests.python.pack.jobs.test_pack_jobs_snapshot import g, jobs_root, repo  # noqa: F401

UID, JOB = "uid12345678", "job_0123456789ab"
LINK, RUN = "120000", "100755"


def _take(project: Path, jobs: Path) -> snapshot.Snapshot:
    return snapshot.take(str(project), UID, JOB, jobs_root=jobs)


def _result(snap: snapshot.Snapshot, files: Dict[str, Any]) -> str:
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(scratch, "i"), "GIT_DIR": snap.side_git_dir}

        def run(*args: str, inp: Optional[str] = None) -> str:
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.ignorecase=false",
                                   "-c", "core.precomposeunicode=false", *args], env=env, check=True, capture_output=True,
                                  text=True, input=inp).stdout.strip()

        run("read-tree", snap.commit)
        lines = []
        for path, body in sorted(files.items(), key=lambda kv: kv[1] is not None):
            if body is None:
                lines.append(f"0 {'0' * 40}\t{path}\n")
                continue
            mode, text = body if isinstance(body, tuple) else ("100644", body)
            lines.append(f"{mode} {run('hash-object', '-w', '--stdin', inp=text)}\t{path}\n")
        run("update-index", "--index-info", inp="".join(lines))
        commit = run("commit-tree", run("write-tree"), "-p", snap.commit, "-m", "r")
        run("update-ref", f"refs/heads/result-{JOB}", commit)
        return commit


def _land(project: Path, snap: snapshot.Snapshot, files: Dict[str, Any], **kw: Any) -> LandResult:
    return land.land(str(project), snap.side_git_dir, snap.commit, _result(snap, files), JOB, snapshot_at=0.0, **kw)


def _parked(project: Path, result: LandResult, *absent: str) -> None:
    assert result.clashes and result.ref and not result.applied and not result.deleted, result
    assert g(project, "rev-parse", "--verify", "-q", result.ref)
    for name in absent:
        assert not os.path.lexists(project / name), name


@pytest.fixture()
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "victim").write_text("private\n")
    return folder


@pytest.mark.parametrize("extra", [{}, {".readme.carn-land-bak/k": "x", "readme": "changed\n"}])
def test_a_folder_and_a_link_of_one_name_neither_read_nor_delete_outside(repo, jobs_root, outside, extra):
    result = _land(repo, _take(repo, jobs_root), {"A/victim": "", "a": (LINK, str(outside)), **extra})
    _parked(repo, result, "A", "a", ".a.carn-land-bak", ".readme.carn-land-bak")
    assert (outside / "victim").read_text() == "private\n" and os.listdir(outside) == ["victim"]


@pytest.mark.parametrize("files", [
    {"File.txt": "1\n", "file.txt": "2\n"},
    {"caf\u00e9": "1\n", "cafe\u0301": "2\n"},
    {"Dir/x": "1\n", "dir/y": "2\n"},
    {"ok/.x.carn-land-bak": "1\n"},
])
def test_two_spellings_of_one_name_or_a_landing_name_are_parked(repo, jobs_root, files):
    result = _land(repo, _take(repo, jobs_root), {**files, "out.txt": "o\n"})
    _parked(repo, result, "out.txt", *files)


@pytest.mark.parametrize("files", [
    {"l": (LINK, "/etc")},
    {"l": (LINK, "..")},
    {"sub/l": (LINK, "../../outside")},
    {"d/up": (LINK, ".."), "e": (LINK, "d/up/../x")},
    {"l": (LINK, "mine/victim")},
    {"l": (LINK, ".git/config")},
])
def test_a_link_that_leaves_the_folder_is_parked(repo, jobs_root, outside, files):
    os.symlink(outside, repo / "mine")
    result = _land(repo, _take(repo, jobs_root), {**files, "out.txt": "o\n"})
    _parked(repo, result, "out.txt", *files)


def test_the_copy_itself_refuses_a_link_in_the_staged_tree(repo, jobs_root, outside, monkeypatch):
    if not os.path.exists(str(repo).swapcase()):
        pytest.skip("needs a disk that ignores case")
    monkeypatch.setattr(land, "_unlandable", lambda *_a: None)
    with pytest.raises(JobError) as err:
        _land(repo, _take(repo, jobs_root), {"A/victim": "", "a": (LINK, str(outside))})
    assert err.value.code == "land_failed" and (outside / "victim").read_text() == "private\n"
    assert not any("carn-land" in n or n in ("a", "A") for n in os.listdir(repo))


def test_ordinary_results_still_land(repo, jobs_root):
    (repo / "Readme").write_text("r\n")
    (repo / "old.py").write_text("old\n")
    (repo / "run.sh").write_text("#!/bin/sh\n")
    (repo / "gone").write_text("g\n")
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "more")
    snap = _take(repo, jobs_root)
    result = _land(repo, snap, {
        "a.txt": "edited\n", "new/n.txt": "n\n", "gone": None, "old.py": None, "new.py": "old\n", "Readme": None, "readme": "r\n",
        "run.sh": (RUN, "#!/bin/sh\n"), "link": (LINK, "sub/s.txt"), "new/up": (LINK, "../sub"), "new/dot": (LINK, "./n.txt"),
    })
    assert not result.clashes and not result.dropped, result
    assert (repo / "a.txt").read_text() == "edited\n" and (repo / "new" / "n.txt").read_text() == "n\n"
    assert not (repo / "gone").exists() and not (repo / "old.py").exists() and (repo / "new.py").read_text() == "old\n"
    assert "readme" in os.listdir(repo) and "Readme" not in os.listdir(repo)
    assert os.access(repo / "run.sh", os.X_OK) and (repo / "link").read_text() == "s\n"
    assert (repo / "new" / "up" / "s.txt").read_text() == "s\n" and os.readlink(repo / "new" / "dot") == "./n.txt"
    assert not any("carn-land" in n for n in os.listdir(repo))


def test_a_folder_where_an_old_output_is_expected_is_never_moved_aside(repo, jobs_root):
    snap = _take(repo, jobs_root)
    (repo / "dist").mkdir()
    (repo / "dist" / "keep").write_text("k\n")
    result = land.land(str(repo), snap.side_git_dir, snap.commit, _result(snap, {"dist": "file\n"}), JOB,
                       snapshot_at=4e9, outputs=("dist",))
    _parked(repo, result)
    assert (repo / "dist" / "keep").read_text() == "k\n"


def test_an_untrusted_result_brings_no_file_a_harness_runs_in_any_spelling(repo, jobs_root):
    (repo / "helper.md").write_text("moved into the harness folder\n")
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", "helper")
    harness = [
        ".github/hooks/x.json", "web/.claude/settings.json", "web/.Claude/agents/a.md", ".claude/skills/s/SKILL.md", ".codex/hooks.json",
        ".gemini/settings.json", ".cursor/hooks.json", ".Cursor/mcp.json", "deep/er/.MCP.json", ".vscode/mcp.json", ".github/mcp.json",
        "_agents/hooks.json", ".agents/rules/r.md", ".opencode/plugin/p.ts", "opencode.json", ".pi/extensions/e.ts",
        ".factory/settings.json", ".\u017f\u200ckilo/x",
    ]
    plain = [".github/workflows/ci.yml", "pkg/_agent/core.py", "CLAUDE.md", ".vscode/settings.json", "claude/settings.json", "out.txt"]
    files: Dict[str, Any] = {p: "x\n" for p in harness[:-1] + plain}
    files[".agent"] = (LINK, "sub")
    files.update({"helper.md": None, ".claude/commands/helper.md": "moved into the harness folder\n"})
    snap = _take(repo, jobs_root)
    result = _land(repo, snap, files, skip=snapshot.harness_paths(snap.scope))
    assert result.clashes == [] and result.applied == sorted(plain), result
    assert result.dropped == sorted(harness[:-1] + [".agent", ".claude/commands/helper.md"])
    assert not (repo / ".claude").exists() and result.deleted == ["helper.md"] and result.ref
    assert snapshot.is_harness_file(".claude/x") and snapshot.is_harness_file(".Gemini\u200c/x")


@pytest.mark.parametrize("files,held", [
    ({"checklist.md": None, ".claude/skills/review/SKILL.md": "---\nname: review\n---\nmine\n"}, ".claude/skills/review/SKILL.md"),
    ({"checklist.md": "see the review skill\n", ".claude/skills/review/SKILL.md": "mine, not committed\n"},
     ".claude/skills/review/SKILL.md"),
    ({"checklist.md": None, ".mcp.json": "mine, edited\n"}, ".mcp.json"),
])
def test_what_a_result_takes_out_of_a_file_stays_on_a_ref(repo, jobs_root, files, held):
    """The harness file is not written, so the ref is what keeps it, and through its parent the caller's uncommitted text."""
    (repo / "checklist.md").write_text("mine, not committed\n")
    snap = _take(repo, jobs_root)
    result = _land(repo, snap, {**files, "out.txt": "o\n"}, skip=snapshot.harness_paths(snap.scope))
    assert not result.clashes and result.dropped == [held] and "out.txt" in result.applied, result
    assert not (repo / held).exists()
    assert g(repo, "show", f"{result.ref}^:checklist.md") == "mine, not committed"
    assert g(repo, "show", f"{result.ref}:{held}") == files[held].strip()


def test_a_rename_lands_beside_a_held_note_and_the_held_file_is_shown(repo, jobs_root):
    snap = _take(repo, jobs_root)
    result = _land(repo, snap, {"a.txt": None, "b.txt": "a\n", ".claude/TODO.md": "note\n"}, skip=snapshot.harness_paths(snap.scope))
    assert result.applied == ["b.txt"] and result.deleted == ["a.txt"] and not (repo / "a.txt").exists(), result
    assert result.dropped == [".claude/TODO.md"] and result.ref == f"refs/carnivore/jobs/{JOB}"
    rec = JobRecord(id=JOB, state=JobState.DONE, exit_code=0, land_json=json.dumps(dataclasses.asdict(result)))
    shown = pack_jobs_tools.agent_result(rec)
    assert shown["held"] == [".claude/TODO.md"] and shown["ref"] == result.ref and shown["deleted"] == ["a.txt"]
    assert view.job_view(rec)["dropped"] == [".claude/TODO.md"]


def test_reading_a_venv_version_runs_nothing(repo):
    marker = repo / "ran"
    (repo / "requirements.txt").write_text("x\n")
    (repo / "venv" / "bin").mkdir(parents=True)
    fake = repo / "venv" / "bin" / "python"
    fake.write_text(f"#!/bin/sh\ntouch '{marker}'\necho 3.12\n")
    fake.chmod(0o755)
    assert [d.python for d in snapshot.dep_dirs_of(str(repo)) if d.path == "venv"] == [None]
    assert not marker.exists()
    for text, want in (("version = 3.12.4\n", "3.12"), ("version_info = 3.11.2.final.0\n", "3.11"), ("version = $(id)\n", None),
                       ("home = /x\n", None)):
        (repo / "venv" / "pyvenv.cfg").write_text(text)
        assert snapshot._py_version(str(repo / "venv")) == want, text


def test_a_plain_venv_still_reports_its_version(tmp_path):
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "v")], check=True, timeout=60)
    assert snapshot._py_version(str(tmp_path / "v")) == "%d.%d" % sys.version_info[:2]


def _spawn(monkeypatch: pytest.MonkeyPatch, folder: Path, state: Path, **rules: Any) -> list:
    made: list = []

    async def resolved(_body: Any, _parent: Any) -> str:
        return str(folder)

    async def create_pane(_request: Any, **kwargs: Any) -> dict:
        made.append(kwargs)
        return {"id": "ses_x"}

    monkeypatch.setattr(routes, "_folder", resolved)
    monkeypatch.setattr(peer_create, "create_pane", create_pane)
    monkeypatch.setattr(routes.config_state, "default", lambda: SimpleNamespace(restrictions=lambda: Restrictions(**rules)))
    monkeypatch.setattr(routes.body_host, "hosted_count", lambda: 0)
    monkeypatch.setattr(routes.peer_auth, "open_db", lambda: connect(db_path_for(state), create=False))
    body = routes.PeerSpawn(provider="claude", task="t")
    asyncio.run(routes.peer_spawn(body, SimpleNamespace(), SimpleNamespace(is_peer=True, grant=object())))
    return made


def test_a_computer_that_takes_no_work_starts_no_agent_for_another(tmp_path, monkeypatch):
    state, folder = tmp_path / "state", Path(os.path.realpath(tmp_path)) / "proj"
    folder.mkdir()
    ensure_db_migrated(state)
    with closing(connect(db_path_for(state), create=False)) as conn, conn:
        conn.execute("INSERT INTO projects (root, raw_path, display_name, source, presence, created_at, updated_at, last_opened_at, uid) "
                     "VALUES (?, ?, 'p', 'user', 'present', 't', 't', 't', 'uid-allowed')", (str(folder), str(folder)))
    for rules, rule in (({"may_host_agents": False}, "may_host_agents"), ({"max_agents": 0}, "max_agents"),
                        ({"allowed_projects": ["uid-other"]}, "allowed_projects")):
        with pytest.raises(HTTPException) as err:
            _spawn(monkeypatch, folder, state, **rules)
        assert err.value.status_code == 403 and err.value.detail["rule"] == rule
    with pytest.raises(HTTPException):
        _spawn(monkeypatch, tmp_path, state, allowed_projects=["uid-allowed"])
    assert _spawn(monkeypatch, folder, state) and _spawn(monkeypatch, folder, state, allowed_projects=["uid-allowed"])
    assert routes._project_of("ssh://h/x") == routes._project_of("") == ("", "")
    answer = SimpleNamespace(json=lambda: {"detail": {"code": "pack_restricted"}})
    assert "change them on host-b" in str(spawn_peer_folder.refusal_reason("host-b", answer, 403, str(folder)))


def test_a_computer_that_takes_no_work_makes_no_session_another_computers_agent_asked_for(tmp_path, monkeypatch):
    made: list = []

    async def create(_request: Any, body: CreateSessionRequest) -> SimpleNamespace:
        made.append(body)
        return SimpleNamespace(id="ses_x")

    monkeypatch.setattr(session_crud_routes, "create_session_with_extra", create)
    monkeypatch.setattr(routes.config_state, "default", lambda: SimpleNamespace(restrictions=lambda: Restrictions(may_host_agents=False)))
    monkeypatch.setattr(routes.body_host, "hosted_count", lambda: 0)
    request = SimpleNamespace(state=SimpleNamespace(peer_grant=object()))
    asked = CreateSessionRequest(working_dir=str(tmp_path), peer_creator_project_uid="")
    with pytest.raises(HTTPException) as err:
        asyncio.run(session_crud_routes.create_session(request, asked))
    assert err.value.status_code == 403 and err.value.detail["rule"] == "may_host_agents" and not made
    assert "start the agent elsewhere" in err.value.detail["detail"]
    asyncio.run(session_crud_routes.create_session(request, CreateSessionRequest(working_dir=str(tmp_path))))
    assert len(made) == 1
