
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from src.core.crosstalk import codex_supervisor
from src.core.crosstalk.delivery import codex_appserver


class _FakeProc:
    def __init__(self, pid: int, rc: int | None = None) -> None:
        self.pid = pid
        self._rc = rc

    def poll(self) -> int | None:
        return self._rc

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return 0 if self._rc is None else self._rc


class _FakePoll:
    def register(self, fd: int, mask: int) -> None:
        del fd, mask

    def poll(self, timeout: int) -> list:
        del timeout
        return []


class _FakeStdin:
    def fileno(self) -> int:
        return 0


def test_app_server_stdio_detaches_from_pty_and_cleans_log(tmp_path: Path, monkeypatch) -> None:
    sock_dir = tmp_path / "sock"
    sock_dir.mkdir(mode=0o700)
    sock = sock_dir / "session.sock"
    log_path = sock.with_suffix(".log")

    monkeypatch.setattr(codex_supervisor.sys, "stdin", _FakeStdin())

    monkeypatch.setattr(codex_appserver, "socket_path", lambda _sid: sock)
    monkeypatch.setattr(os, "tcgetpgrp", lambda _fd: 100)
    monkeypatch.setattr(os, "tcsetpgrp", lambda _fd, _pg: None)
    monkeypatch.setattr(codex_supervisor, "_stop", lambda _p: None)
    monkeypatch.setattr(codex_supervisor.select, "poll", _FakePoll)
    monkeypatch.setattr(codex_supervisor.signal, "signal", lambda _s, _h: None)

    spawned: list[tuple[list[str], dict]] = []

    def fake_popen(cmd: list[str], **kwargs) -> _FakeProc:
        spawned.append((cmd, dict(kwargs)))
        if "app-server" in cmd:
            assert kwargs["stdin"] == subprocess.DEVNULL
            assert isinstance(kwargs["stdout"], int)
            assert kwargs["stderr"] == subprocess.STDOUT
            os.write(kwargs["stdout"], b"ERROR codex_core::util: Orphan custom tool call output\n")
            sock.write_bytes(b"")
            assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
            return _FakeProc(200, rc=None)
        assert "stdin" not in kwargs and "stdout" not in kwargs and "stderr" not in kwargs
        return _FakeProc(201, rc=0)

    monkeypatch.setattr(codex_supervisor.subprocess, "Popen", fake_popen)

    rc = codex_supervisor.run({"server": [], "tui": []})
    assert rc == 0
    assert len(spawned) == 2
    assert not sock.exists()
    assert not log_path.exists()


def test_app_server_startup_failure_prints_log_tail(tmp_path: Path, monkeypatch, capsys) -> None:
    sock_dir = tmp_path / "sock"
    sock_dir.mkdir(mode=0o700)
    sock = sock_dir / "fail.sock"

    monkeypatch.setattr(codex_supervisor.sys, "stdin", _FakeStdin())

    monkeypatch.setattr(codex_appserver, "socket_path", lambda _sid: sock)
    monkeypatch.setattr(os, "tcgetpgrp", lambda _fd: 100)
    monkeypatch.setattr(os, "tcsetpgrp", lambda _fd, _pg: None)
    monkeypatch.setattr(codex_supervisor, "_stop", lambda _p: None)
    monkeypatch.setattr(codex_supervisor.signal, "signal", lambda _s, _h: None)

    def fake_popen(cmd: list[str], **kwargs) -> _FakeProc:
        del cmd
        os.write(kwargs["stdout"], b"fatal: cannot bind socket\n")
        return _FakeProc(300, rc=2)

    monkeypatch.setattr(codex_supervisor.subprocess, "Popen", fake_popen)

    rc = codex_supervisor.run({"server": [], "tui": []})
    assert rc == 2
    assert "fatal: cannot bind socket" in capsys.readouterr().err
