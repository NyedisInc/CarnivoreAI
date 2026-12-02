
from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from src.core.launch_profiles import launch_shell as ls


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(ls, "_workspace_default_shell", lambda: "")
    monkeypatch.setattr("src.core.shell_init._install_dirs_on_path", lambda: "")
    ls._resolve.cache_clear()
    yield
    ls._resolve.cache_clear()


def _login(monkeypatch, path: str) -> None:
    monkeypatch.setenv("SHELL", path)


def _need(name: str) -> str:
    found = shutil.which(name)
    if not found:
        pytest.skip(f"{name} not installed")
    return found


def test_zsh_sources_zshrc_in_its_own_c(monkeypatch):
    _login(monkeypatch, _need("zsh"))
    built = ls.wrap("cld", source_rc=True)
    assert built.startswith("zsh -c ") and "~/.zshrc" in built and "bashrc" not in built


def test_bash_runs_interactive_so_its_own_startup_reads_bashrc(monkeypatch):
    _login(monkeypatch, _need("bash"))
    built = ls.wrap("cld", source_rc=True)
    assert built.startswith(("bash -ic ", "/")) and " -ic " in built and "zshrc" not in built
    assert " -c " in ls.wrap("cld", source_rc=False)


def test_sh_sources_env_only(monkeypatch):
    _login(monkeypatch, "/bin/sh")
    assert '"$ENV"' in ls.rc_source() and "~/." not in ls.rc_source()


def test_fish_login_shell_launches_under_sh_with_no_rc(monkeypatch, tmp_path):
    monkeypatch.setattr(ls, "_runnable", lambda c: c if c in ("/usr/bin/fish", "/bin/sh") else None)
    monkeypatch.setenv("HOME", str(tmp_path))
    _login(monkeypatch, "/usr/bin/fish")
    built = ls.wrap("echo hi", source_rc=True)
    assert "fish" not in built and built.startswith(("sh -c ", "/bin/sh -c "))
    assert ls.rc_source().count("if [ -r") == 1 and '"$ENV"' in ls.rc_source()


def test_fish_login_with_a_zshrc_launches_under_zsh(monkeypatch, tmp_path):
    zsh = _need("zsh")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".zshrc").write_text("")
    _login(monkeypatch, "/usr/bin/fish")
    monkeypatch.setattr(ls, "_runnable", lambda c: c if c == "/usr/bin/fish" else (zsh if c == "zsh" else None))
    assert ls.launch_shell().path == zsh


def test_bash_launch_loads_a_stock_interactive_guarded_bashrc(monkeypatch, tmp_path):
    _login(monkeypatch, _need("bash"))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".bashrc").write_text("case $- in *i*) ;; *) return;; esac\nexport RC_MARK=guarded\n")
    out = subprocess.run(["/bin/sh", "-c", ls.wrap('echo "[$RC_MARK]"', source_rc=True)], capture_output=True, text=True, timeout=20)
    assert out.stdout.strip().endswith("[guarded]")


def test_default_shell_override_wins_over_login_shell(monkeypatch):
    _login(monkeypatch, "/bin/sh")
    bash = _need("bash")
    assert ls.launch_shell(bash).path == bash


def test_unrunnable_override_falls_back_to_login_shell(monkeypatch):
    _login(monkeypatch, "/bin/sh")
    assert ls.launch_shell("/nonexistent/shell").path == "/bin/sh"


def test_no_shell_anywhere_is_bin_sh_never_zsh(monkeypatch):
    monkeypatch.delenv("SHELL", raising=False)
    monkeypatch.setattr(ls, "_login_shell", lambda: None)
    assert ls.launch_shell().path == "/bin/sh"


@pytest.mark.parametrize("name", ["sh", "bash", "zsh"])
def test_rendered_launch_runs_and_a_missing_rc_never_fails_it(monkeypatch, tmp_path, name):
    shell = _need(name)
    _login(monkeypatch, shell)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ENV", raising=False)
    out = subprocess.run(["/bin/sh", "-c", ls.wrap('echo "[$RC_MARK]"', source_rc=True)], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0 and out.stdout.strip().splitlines()[-1] == "[]"


@pytest.mark.parametrize("name,rc", [("bash", ".bashrc"), ("zsh", ".zshrc")])
def test_rendered_launch_sources_the_shells_own_rc(monkeypatch, tmp_path, name, rc):
    _login(monkeypatch, _need(name))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / rc).write_text("export RC_MARK=from-rc\necho banner\n")
    out = subprocess.run(["/bin/sh", "-c", ls.wrap('echo "[$RC_MARK]"', source_rc=True)], capture_output=True, text=True, timeout=20)
    assert out.stdout.strip().endswith("[from-rc]")


def test_path_edit_is_posix_and_dedupes(monkeypatch, tmp_path):
    from src.core import shell_init

    monkeypatch.undo()
    monkeypatch.setattr(ls, "_workspace_default_shell", lambda: "")
    monkeypatch.setattr("src.core.kill_guard.shims.pane_guard_dir", lambda: "/g d")
    monkeypatch.setattr("src.core.launch_profiles.installed.path_with_install_dirs", lambda _p: "/usr/bin:/opt/x")
    text = shell_init._install_dirs_on_path()
    assert "typeset" not in text and "path=" not in text
    out = subprocess.run(["/bin/sh", "-c", text + 'echo "$PATH"'], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"}, timeout=20)
    assert out.stdout.strip() == "/g d:/usr/bin:/bin:/opt/x"
