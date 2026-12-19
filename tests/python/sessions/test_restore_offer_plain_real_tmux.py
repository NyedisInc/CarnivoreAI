
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_rop_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_rop_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.core import conversation_writers as cw
from src.core import session_journal_store as store
from src.core.claude_resume_argv import is_claude_command
from src.core.session_agent_infer import flag_signature
from src.core.session_journal_measure import _pane_facts
from src.core.session_journal_observe import observe
from src.core.session_restore_offer import offer_candidates
from src.core.tmux_backend import SESSION_PREFIX, TmuxBackend

from tests import socket_guard

requires_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not on PATH")

PLAIN, AGENT = f"{SESSION_PREFIX}plain_3519", f"{SESSION_PREFIX}agent_3519"
T0 = "2026-12-13T13:40:00Z"


def _row(uuid: str, name: str, epoch: Any, **changes: Any) -> Dict[str, Any]:
    return {"id": 1, "session_uuid": uuid, "tmux_name": name, "tmux_created_epoch": epoch, "origin": "adopted", "title": None,
            "agent_type": None, "agent_family": None, "claude_session_uuid": None, "working_dir": "/w", "archived_at": None,
            "lifecycle": "stopped", "lifecycle_source": "tmux_missing", **changes}


def _listing(backend: TmuxBackend) -> List[Dict[str, Any]]:
    return list(backend.list_pane_status_all(fresh=True).sessions or [])


def _measure(backend: TmuxBackend, panes: List[Dict[str, Any]], rows: Dict[Any, Dict[str, Any]]):
    table = cw.read_process_table()
    by_pid = {w.pid: w for w in cw.live_writers(table, is_claude_command)}
    return [_pane_facts(p, table, by_pid, rows.get((p["name"], p.get("created_at_epoch"))), is_claude_command, flag_signature)
            for p in panes]


@requires_tmux
def test_a_plain_terminal_that_ends_is_not_offered_and_an_agent_is():
    sock = socket_guard.derive_test_socket("rop3519")
    backend = TmuxBackend.for_external(session_name=PLAIN, working_dir=Path(tempfile.gettempdir()), on_output=None, socket_name=sock)
    try:
        for name, cmd in ((PLAIN, "sleep 120"), (AGENT, "exec -a claude sleep 120")):
            rc, _, err = backend._run_tmux_sync("new-session", "-d", "-s", name, "-x", "120", "-y", "20", "bash", "-c", cmd, check=False)
            assert rc == 0, err.decode("utf-8", errors="replace")
        deadline, facts = time.monotonic() + 5.0, []
        while time.monotonic() < deadline:
            panes = _listing(backend)
            rows = {(p["name"], p.get("created_at_epoch")): _row(p["name"], p["name"], p.get("created_at_epoch")) for p in panes}
            facts = _measure(backend, panes, rows)
            if any(f.claude_pid for f in facts):
                break
            time.sleep(0.1)
        by_name = {f.name: f for f in facts}
        assert by_name[PLAIN].plain_terminal is True and by_name[AGENT].plain_terminal is False, by_name
        journal = observe(store.empty_journal(), listing_ok=True, listing_complete=True, panes=facts, rows_by_instance=rows,
                          groups={}, now_iso=T0).journal

        for name in (PLAIN, AGENT):
            backend._run_tmux_sync("kill-session", "-t", f"={name}", check=False)
        rc, _, _ = backend._run_tmux_sync("new-session", "-d", "-s", "other", "sleep 5", check=False)
        assert rc == 0
        assert {p["name"] for p in _listing(backend)} == {"other"}, "both sessions must be measured gone"
        for entry in journal["sessions"].values():
            entry.update(state="gone", gone_reason="absent", gone_at=T0)
        offered = offer_candidates(journal, list(rows.values()), live_instances=set())
        assert [c["tmux_name"] for c in offered] == [AGENT], offered
    finally:
        os.system(f"{shutil.which('tmux')} -L {sock} kill-server >/dev/null 2>&1")
