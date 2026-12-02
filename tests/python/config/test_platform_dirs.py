from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path

import pytest

from src.config import platform_dirs, state_paths

ROOT = Path(__file__).resolve().parents[3]

LIBRARY_LITERAL_ALLOWLIST = {
    "src/core/retention/constants.py",
    "src/core/mcp_health/client_log.py",
    "src/core/pack/machines/probe.py",
    "macOS/launchagent-installer.js",
    "macOS/tray-menu/actions/troubleshoot.js",
}
_CODE_LITERAL = re.compile(r"""["']Library["']\s*[,/]\s*["'](?:Application Support|Logs|Caches)["']""")


def _state_dir_with(monkeypatch, tmp_path, platform, xdg):
    monkeypatch.setenv("HOME", str(tmp_path))
    for var in ("CARNIVORE_STATE_DIR", "CLOUDE_STATE_DIR"):
        monkeypatch.delenv(var, raising=False)
    if xdg is None:
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_DATA_HOME", xdg)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(state_paths, "_legacy_migration_outcomes", {})
    return state_paths.state_dir(None)


def test_linux_follows_xdg_data_home(monkeypatch, tmp_path):
    xdg = tmp_path / "xdg"
    assert _state_dir_with(monkeypatch, tmp_path, "linux", str(xdg)) == xdg / "Carnivore"
    default = tmp_path / ".local" / "share" / "Carnivore"
    assert _state_dir_with(monkeypatch, tmp_path, "linux", None) == default
    assert _state_dir_with(monkeypatch, tmp_path, "linux", "") == default
    assert _state_dir_with(monkeypatch, tmp_path, "linux", "relative/dir") == default


def test_linux_log_and_cache_roots(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "c"))
    assert platform_dirs.log_root() == tmp_path / ".local" / "state"
    assert platform_dirs.cache_root() == tmp_path / "c"


def test_darwin_is_the_old_library_path(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "ignored"))
    assert _state_dir_with(monkeypatch, tmp_path, "darwin", str(tmp_path / "ignored")) == (
        tmp_path / "Library" / "Application Support" / "Carnivore"
    )
    assert platform_dirs.log_root() == tmp_path / "Library" / "Logs"
    assert platform_dirs.cache_root() == tmp_path / "Library" / "Caches"


def test_no_new_library_literal():
    offenders = []
    for base, suffixes in (("src", {".py"}), ("macOS", {".js"})):
        for path in sorted((ROOT / base).rglob("*")):
            rel = path.relative_to(ROOT).as_posix()
            if path.suffix not in suffixes or "node_modules" in rel or rel in LIBRARY_LITERAL_ALLOWLIST:
                continue
            if rel in ("src/config/platform_dirs.py", "macOS/platform-dirs.js"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if _CODE_LITERAL.search(text):
                offenders.append(rel)
    assert not offenders, f"new Library/Application Support literal, use platform_dirs: {offenders}"


def test_guard_can_go_red():
    assert _CODE_LITERAL.search('Path.home() / "Library" / "Application Support"')
    assert _CODE_LITERAL.search('Path.home() / "Library" / "Logs" / "x"')
    assert _CODE_LITERAL.search("path.join(os.homedir(), 'Library', 'Caches')")


def test_linux_state_dir_is_0700_even_under_a_loose_umask(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    old_umask = os.umask(0o002)
    try:
        created = _state_dir_with(monkeypatch, tmp_path, "linux", None)
        assert stat.S_IMODE(created.stat().st_mode) == 0o700
        created.chmod(0o755)
        assert stat.S_IMODE(_state_dir_with(monkeypatch, tmp_path, "linux", None).stat().st_mode) == 0o700
        target = tmp_path / "elsewhere"
        target.mkdir(mode=0o755)
        target.chmod(0o755)
        link = tmp_path / "linkdir"
        link.symlink_to(target)
        platform_dirs.ensure_private_dir(link)
        assert stat.S_IMODE(target.stat().st_mode) == 0o755
    finally:
        os.umask(old_umask)


def test_darwin_state_dir_mode_untouched(monkeypatch, tmp_path):
    first = _state_dir_with(monkeypatch, tmp_path, "darwin", None)
    first.chmod(0o755)
    again = _state_dir_with(monkeypatch, tmp_path, "darwin", None)
    assert stat.S_IMODE(again.stat().st_mode) == 0o755


def test_setup_auth_imports_under_a_bare_system_python() -> None:
    import subprocess
    import sys
    from pathlib import Path

    root = ROOT
    code = f"import sys; sys.path.insert(0, {str(root)!r}); sys.modules['pydantic'] = None; import setup_auth"
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr[-400:]
