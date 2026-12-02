
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
REAL_SCRIPT = REPO / "scripts" / "admin-build-check.sh"
OUTPUTS = ["admin.js", "admin.css", "index.html"]


def _exe(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _repo(tmp_path: Path, committed_outputs: list[str]) -> Path:
    repo = tmp_path / "repo"
    (repo / "web").mkdir(parents=True)
    (repo / "web" / "vite.admin.config.ts").write_text("export default {};\n")
    for name in committed_outputs:
        out = repo / "hosted" / "catalog" / "admin" / "dist" / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("x")
    (repo / "scripts").mkdir()
    shutil.copy(REAL_SCRIPT, repo / "scripts" / "admin-build-check.sh")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True, capture_output=True)
    return repo


def _run(repo: Path, tmp_path: Path, fail_status: bool = False, build_creates: list[str] | None = None) -> subprocess.CompletedProcess:
    real_git = shutil.which("git")
    bindir = tmp_path / "bin"
    creates = "".join(
        f'mkdir -p "$(dirname hosted/catalog/admin/dist/{n})"; echo x > hosted/catalog/admin/dist/{n}\n'
        for n in (build_creates or [])
    )
    _exe(bindir / "npm", f'#!/bin/sh\ncd "{repo}"\n{creates}exit 0\n')
    guard = 'if [ "$1" = status ]; then exit 128; fi\n' if fail_status else ""
    _exe(bindir / "git", f'#!/bin/sh\n{guard}exec "{real_git}" "$@"\n')
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", CLOUDE_WEB_CHECK_NO_INSTALL="1")
    return subprocess.run(
        ["bash", str(repo / "scripts" / "admin-build-check.sh")],
        cwd=repo, env=env, capture_output=True, text=True, timeout=60,
    )


def test_admin_green_control_reaches_bundle_current(tmp_path: Path) -> None:
    repo = _repo(tmp_path, OUTPUTS)
    done = _run(repo, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "ADMIN BUNDLE CURRENT" in done.stdout


def test_admin_failing_git_status_is_cannot_evaluate(tmp_path: Path) -> None:
    repo = _repo(tmp_path, OUTPUTS)
    done = _run(repo, tmp_path, fail_status=True)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "CANNOT EVALUATE" in done.stderr
    assert "ADMIN BUNDLE CURRENT" not in done.stdout


def test_admin_missing_expected_output_is_incomplete(tmp_path: Path) -> None:
    repo = _repo(tmp_path, ["admin.css", "index.html"])
    done = _run(repo, tmp_path)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "ADMIN BUNDLE INCOMPLETE" in done.stderr
    assert "admin.js" in done.stderr


def test_admin_untracked_expected_output_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path, ["admin.css", "index.html"])
    done = _run(repo, tmp_path, build_creates=["admin.js"])
    assert done.returncode == 1, done.stdout + done.stderr
    assert "ADMIN BUNDLE NOT COMMITTED" in done.stderr
    assert "admin.js" in done.stderr
