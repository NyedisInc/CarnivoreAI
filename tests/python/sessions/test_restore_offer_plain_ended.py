
from __future__ import annotations

import pytest

from src.core import conversation_writers as cw
from src.core import session_journal_store as store
from src.core import session_journal_task as task
from src.core.session_journal_measure import Measurement, _plain_measured
from src.core.session_journal_observe import PaneFacts, observe
from src.core.session_restore_offer import OFFER_OPEN, fold_offer, offer_candidates

T0, T1 = "2026-12-13T13:40:00Z", "2026-12-13T13:51:00Z"
EPOCH = 1797025228
NAME = "signal-fire"


def _row(**changes):
    return {"id": 1122, "session_uuid": "S", "tmux_name": NAME, "tmux_created_epoch": EPOCH, "origin": "adopted", "title": None,
            "agent_type": None, "agent_family": None, "agent_family_source": "unknown", "claude_session_uuid": None,
            "working_dir": "/w", "archived_at": None, "lifecycle": "stopped", "lifecycle_source": "tmux_missing", **changes}


def _measured(panes, rows, server=True):
    return Measurement(listing_ok=True, listing_complete=True, listing_reason=None if server else "no_server", panes=panes,
                       writers=[], rows=list(rows), groups={}, rows_ok=True, writers_ok=True)


@pytest.fixture
def lose(tmp_path, monkeypatch):
    def run(row, plain, *, boot=False, strip=False, **facts):
        pane = PaneFacts(name=NAME, epoch=EPOCH, plain_terminal=plain, **facts)
        journal = observe(store.empty_journal(), listing_ok=True, listing_complete=True, panes=[pane],
                          rows_by_instance={(NAME, EPOCH): row}, groups={}, now_iso=T0).journal
        if strip:
            journal["sessions"][next(iter(journal["sessions"]))].pop("plain_terminal_measured")
        store.save_journal(tmp_path, journal)
        other = PaneFacts(name="other", epoch=5)
        monkeypatch.setattr(task, "measure", lambda *a, **k: _measured([other], [row], server=True))
        monkeypatch.setattr(task.store, "now_iso", lambda: T1)
        if boot:
            monkeypatch.setattr(task, "measure", lambda *a, **k: _measured([], [row], server=False))
            task.boot_pass(tmp_path, None, "cloude", tmp_path / "db", [])
        else:
            task.observe_pass(tmp_path, None, "cloude", tmp_path / "db", [])
        return store.load_journal(tmp_path).journal.get("offer")
    return run


def _ids(offer):
    return [c["session_uuid"] for c in offer["candidates"]]


@pytest.mark.parametrize("boot", [False, True], ids=["pass", "after_reboot_or_server_loss"])
def test_an_adopted_plain_terminal_that_ended_is_not_offered(lose, boot):
    assert lose(_row(), True, boot=boot) is None


@pytest.mark.parametrize("row, plain", [
    (_row(agent_family="claude", agent_type="claude", claude_session_uuid="c-1"), False),
    (_row(agent_family="codex", agent_type="codex"), False),
    (_row(), None),
    (_row(), False),
], ids=["claude", "codex", "not_measured", "agent_seen_in_tree"])
@pytest.mark.parametrize("boot", [False, True])
def test_an_agent_or_an_unmeasured_terminal_is_still_offered(lose, row, plain, boot):
    assert _ids(lose(row, plain, boot=boot)) == ["S"]


def test_an_old_journal_entry_without_the_measurement_is_offered(lose):
    assert _ids(lose(_row(), True, strip=True)) == ["S"]


def test_a_terminal_where_an_agent_ran_earlier_is_offered(lose):
    assert _ids(lose(_row(claude_session_uuid="c-7"), True)) == ["S"]
    assert _ids(lose(_row(), True, conversation="c-8", argv="claude")) == ["S"]


def test_a_shell_carnivore_created_itself_is_offered(lose):
    assert _ids(lose(_row(origin="created", agent_family="shell", agent_type="shell"), True)) == ["S"]


def test_an_open_offer_is_not_extended_by_a_plain_terminal():
    agent = _row(session_uuid="A", id=1, tmux_name="agent", agent_family="claude", agent_type="claude", claude_session_uuid="c")
    plain = _row(session_uuid="P", id=2, tmux_name="plain")
    sessions = {}
    for row in (agent, plain):
        sessions.update(observe({"sessions": sessions}, listing_ok=True, listing_complete=True,
                                panes=[PaneFacts(name=row["tmux_name"], epoch=EPOCH, plain_terminal=row is plain)],
                                rows_by_instance={(row["tmux_name"], EPOCH): row}, groups={}, now_iso=T0).journal["sessions"])
    for entry in sessions.values():
        entry.update(state="gone", gone_reason="absent", gone_at=T1)
    journal = {"sessions": sessions}
    fresh = offer_candidates(journal, [agent, plain], live_instances=set())
    assert [c["session_uuid"] for c in fresh] == ["A"]
    offer, minted = fold_offer(None, fresh, reason="sessions_gone", now_iso=T1, boot_epoch=None)
    again, changed = fold_offer(offer, offer_candidates(journal, [plain], live_instances=set()), reason="sessions_gone",
                                now_iso=T1, boot_epoch=None)
    assert minted and not changed and again["id"] == offer["id"] and again["state"] == OFFER_OPEN


def _Table(*commands, root=9):
    rows = [cw.Proc(pid=root, ppid=1, lstart="", command="-zsh")]
    rows += [cw.Proc(pid=10 + i, ppid=root, lstart="", command=c) for i, c in enumerate(commands)]
    return cw.ProcessTable.from_rows(rows)


@pytest.mark.parametrize("table, row, expected", [
    (_Table("node app.js"), _row(), True),
    (_Table("python3 -m http.server 8000"), _row(), True),
    (_Table("claude --chrome"), _row(), False),
    (_Table("node /x/bin/codex --yolo"), _row(), False),
    (_Table(), _row(agent_family="claude", claude_session_uuid="c"), False),
    (None, _row(), None),
    (_Table("sleep 1", root=77), _row(), None),
    *[(_Table(cmd), _row(), False) for cmd in (
        "gemini --yolo", "node /x/bin/gemini", "/usr/local/bin/cursor-agent", "opencode", "amp", "droid", "kilo", "pi",
        "python3 /x/copilot", "/opt/agy")],
    *[(_Table(cmd), _row(), None) for cmd in (
        "ssh box", "mosh box", "docker exec -it c sh", "podman exec c sh", "kubectl exec -it p -- sh", "tmux attach", "screen -r")],
], ids=["plain_node", "plain_python_server", "claude", "codex", "row_names_an_agent", "table_unread", "pid_missing_from_table",
        *[f"agent_{i}" for i in range(10)], *[f"carrier_{i}" for i in range(7)]])
def test_the_measurement_is_true_only_when_the_tree_was_read_and_held_no_agent(table, row, expected):
    assert _plain_measured({"pid": 9}, table, row, False) is expected


def test_a_dead_pane_is_not_measured():
    assert _plain_measured({"pid": 9}, _Table("-zsh"), _row(), True) is None


def test_the_real_case_a_dev_server_under_zsh_reads_plain():
    for cmd in ("node server.js", "python3 -m uvicorn app:app", "npm run dev"):
        assert _plain_measured({"pid": 9}, _Table(cmd), _row(), False) is True


def test_a_doubtful_pass_does_not_keep_an_earlier_plain_value():
    first = observe(store.empty_journal(), listing_ok=True, listing_complete=True,
                    panes=[PaneFacts(name=NAME, epoch=EPOCH, plain_terminal=True)], rows_by_instance={(NAME, EPOCH): _row()},
                    groups={}, now_iso=T0).journal

    def after(**facts):
        j = observe(first, listing_ok=True, listing_complete=True, panes=[PaneFacts(name=NAME, epoch=EPOCH, **facts)],
                    rows_by_instance={(NAME, EPOCH): _row()}, groups={}, now_iso=T1).journal
        return next(iter(j["sessions"].values()))["plain_terminal_measured"]

    assert after(plain_terminal=None, plain_terminal_carry=False) is None, "doubtful: pid missing or a carrier"
    assert after(plain_terminal=None, plain_terminal_carry=True) is True, "table unreadable or dead pane"
    assert after(plain_terminal=False) is False
