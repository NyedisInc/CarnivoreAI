
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from src.api import recreate_routes
from src.core.attention import codex_gather, codex_pane_home, fs_event_index
from src.core.provider_ledger import codex_homes
from src.core.session_imported_restart import DIRECTORY_MEASURED, resume_directory


def _write_rollout(home: Path, tid: str, content: str, mtime: float) -> Path:
    day = home / "sessions" / "2026" / "12" / "16"
    day.mkdir(parents=True, exist_ok=True)
    path = day / f"rollout-2026-12-16T09-55-00-{tid}.jsonl"
    path.write_text(content, encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def test_codex_home_for_thread_prefers_newest_migrated_rollout_and_handles_cross_home_index(
    tmp_path: Path, monkeypatch
) -> None:
    tid = "00000000-0000-7000-8000-000000000001"
    old_home = tmp_path / "acct-a"
    new_home = tmp_path / "acct-b"
    default_home = tmp_path / "default-codex"
    default_home.mkdir()
    old_file = _write_rollout(old_home, tid, '{"old":1}\n', mtime=1700000000.0)
    new_file = _write_rollout(new_home, tid, '{"new":2,"extra":"more"}\n', mtime=1700090000.0)

    class _FakeIndex:
        ready = True

        def covers(self, root: str) -> bool:
            return root.startswith(str(tmp_path))

        def lookup(self, uuid: str, family: str):
            return str(old_file) if uuid == tid and family == fs_event_index.CODEX else None

        def paths(self, uuid: str, family: str):
            return (str(old_file),)

        def complete(self, root: str) -> bool:
            return False

    monkeypatch.setattr(fs_event_index, "current", lambda: _FakeIndex())
    monkeypatch.setattr(codex_pane_home, "DEFAULT_CODEX_HOME", str(default_home))
    monkeypatch.setattr(codex_gather, "DEFAULT_CODEX_HOME", str(default_home))
    monkeypatch.setattr(
        codex_homes,
        "codex_account_homes",
        lambda _cfg: [SimpleNamespace(path=old_home), SimpleNamespace(path=new_home)],
    )

    assert codex_gather.rollout_path_in_sessions(str(new_home), tid) == str(new_file)
    assert codex_pane_home.codex_home_for_thread(tid) == str(new_home)
    measured = resume_directory("/tmp/work", tid, family="codex")
    assert measured.outcome == DIRECTORY_MEASURED
    assert measured.transcript_path == str(new_file)


def test_recreate_gather_passes_codex_home_for_row(tmp_path: Path, monkeypatch) -> None:
    tid = "00000000-0000-7000-8000-000000000001"
    managed_home = tmp_path / "acct-b"
    default_home = tmp_path / "empty-default-codex"
    (default_home / "sessions").mkdir(parents=True)
    rollout = _write_rollout(managed_home, tid, '{"ok":true}\n', mtime=1700090000.0)

    fake_row = {
        "id": 647,
        "session_uuid": "00000000-0000-4000-8000-000000000002",
        "tmux_socket": "cloude",
        "tmux_name": "carnivore_Home-7",
        "tmux_created_epoch": 1797441620,
        "working_dir": "/Users/alice/cloude-projects/Home",
        "agent_type": "codex-yolo-2",
        "agent_family": "codex",
        "claude_session_uuid": tid,
        "launch_record": '{"account":{"id":"acct-b","mode":"follow_active"}}',
    }
    monkeypatch.setattr(recreate_routes.row_probe, "read_row", lambda _u: SimpleNamespace(ok=True, row=fake_row))
    monkeypatch.setattr(recreate_routes, "_resolved", lambda _res, _u: fake_row)
    monkeypatch.setattr(recreate_routes.row_probe, "measure_row_presence", lambda *_a: SimpleNamespace(outcome="gone"))
    monkeypatch.setattr(codex_gather, "DEFAULT_CODEX_HOME", str(default_home))
    monkeypatch.setattr(codex_pane_home, "codex_home_for_row", lambda *_a, **_kw: str(managed_home))

    facts = recreate_routes._gather(fake_row["session_uuid"])
    assert facts["directory"].outcome == DIRECTORY_MEASURED
    assert facts["directory"].transcript_path == str(rollout)
