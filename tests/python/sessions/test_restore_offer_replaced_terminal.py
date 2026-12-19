
from __future__ import annotations

import pytest

from src.core import session_journal_store as store
from src.core import session_journal_task as task
from src.core.mass_death import interrupted
from src.core.session_journal_measure import Measurement
from src.core.session_journal_observe import PaneFacts, observe
from src.core.session_restore_offer import OFFER_OPEN, OFFER_SUPERSEDED

T0 = "2026-12-12T16:55:02Z"
T1 = "2026-12-12T16:59:32Z"
T2 = "2026-12-12T17:00:02Z"
OLD_EPOCH, NEW_EPOCH = 1797025228, 1797094754
NAME = "signal-fire"


def _row(**changes):
    return {"id": 1122, "session_uuid": "S", "tmux_name": NAME, "tmux_created_epoch": OLD_EPOCH, "title": None,
            "agent_type": None, "agent_family": None, "claude_session_uuid": None, "working_dir": "/w",
            "archived_at": None, "lifecycle": "stopped", "lifecycle_source": "tmux_missing", **changes}


def _pane(name=NAME, epoch=NEW_EPOCH, **facts):
    return PaneFacts(name=name, epoch=epoch, **facts)


def _measured(panes, rows):
    return Measurement(listing_ok=True, listing_complete=True, listing_reason=None, panes=panes, writers=[], rows=list(rows),
                       groups={}, rows_ok=True, writers_ok=True)


@pytest.fixture
def run_pass(tmp_path, monkeypatch):
    def seed(row, **facts):
        journal = observe(store.empty_journal(), listing_ok=True, listing_complete=True,
                          panes=[_pane(epoch=OLD_EPOCH, **facts)], rows_by_instance={(NAME, OLD_EPOCH): row},
                          groups={}, now_iso=T0).journal
        store.save_journal(tmp_path, journal)

    def run(now, panes, *rows):
        monkeypatch.setattr(task, "measure", lambda *a, **k: _measured(panes, rows))
        monkeypatch.setattr(task.store, "now_iso", lambda: now)
        sink = []
        task.observe_pass(tmp_path, None, "cloude", tmp_path / "db", sink)
        assert sink == [], "a plain terminal is never typed into"
        return store.load_journal(tmp_path).journal.get("offer")

    run.seed = seed
    return run


def test_a_terminal_already_back_under_its_name_is_not_offered(run_pass):
    run_pass.seed(_row())
    assert run_pass(T1, [_pane(), _pane("other", 5)], _row()) is None


def test_a_terminal_that_stayed_gone_is_still_offered(run_pass):
    run_pass.seed(_row())
    offer = run_pass(T1, [_pane("other", 5)], _row())
    assert offer["state"] == OFFER_OPEN and [c["session_uuid"] for c in offer["candidates"]] == ["S"]


def test_an_offer_is_withdrawn_when_the_terminal_returns_on_a_later_pass(run_pass):
    run_pass.seed(_row())
    assert run_pass(T1, [_pane("other", 5)], _row())["state"] == OFFER_OPEN
    offer = run_pass(T2, [_pane(), _pane("other", 5)], _row())
    assert offer["state"] == OFFER_SUPERSEDED and offer["candidates"] == []


def test_a_dead_pane_holding_the_name_is_not_a_return(run_pass):
    run_pass.seed(_row())
    offer = run_pass(T1, [_pane(dead=True), _pane("other", 5)], _row())
    assert offer and offer["state"] == OFFER_OPEN


@pytest.mark.parametrize("row, facts", [
    (_row(agent_family="claude", agent_type="claude", claude_session_uuid="c-1"), {}),
    (_row(agent_family="codex", agent_type="codex"), {}),
    (_row(), {"claude_pid": 7, "argv": "claude --chrome", "conversation": "c-2"}),
    (_row(agent_type="custom-agent"), {}),
])
def test_a_lost_agent_is_offered_even_when_its_name_was_taken(run_pass, row, facts):
    run_pass.seed(row, **facts)
    offer = run_pass(T1, [_pane(), _pane("other", 5)], row)
    assert offer and [c["session_uuid"] for c in offer["candidates"]] == ["S"]
    assert run_pass(T2, [_pane(), _pane("other", 5)], row)["state"] == OFFER_OPEN, "and it is not withdrawn"


def test_a_recorded_shell_row_counts_as_a_plain_terminal(run_pass):
    row = _row(agent_family="shell", agent_type="shell")
    run_pass.seed(row)
    assert run_pass(T1, [_pane()], row) is None


_AGENT_ROW = {"id": 9, "session_uuid": "N", "tmux_created_epoch": NEW_EPOCH, "agent_family": "claude", "agent_type": "claude",
              "claude_session_uuid": "c-9", "lifecycle": "running", "lifecycle_source": "create"}


@pytest.mark.parametrize("newcomer, extra_rows", [
    (_pane(claude_pid=7, argv="claude --chrome"), []),
    (_pane(), [_row(**_AGENT_ROW)]),
])
def test_an_agent_that_took_the_name_is_not_the_terminal_coming_back(run_pass, newcomer, extra_rows):
    run_pass.seed(_row())
    rows = [_row(), *extra_rows]
    assert run_pass(T1, [newcomer, _pane("other", 5)], *rows)["state"] == OFFER_OPEN
    assert run_pass(T2, [newcomer, _pane("other", 5)], *rows)["state"] == OFFER_OPEN, "and it is not withdrawn"


def test_an_unread_process_table_hides_nothing(run_pass, tmp_path, monkeypatch):
    run_pass.seed(_row())
    blind = _measured([_pane()], [_row()])
    blind.writers_ok = False
    monkeypatch.setattr(task, "measure", lambda *a, **k: blind)
    monkeypatch.setattr(task.store, "now_iso", lambda: T1)
    task.observe_pass(tmp_path, None, "cloude", tmp_path / "db", [])
    assert store.load_journal(tmp_path).journal["offer"]["state"] == OFFER_OPEN


def test_a_running_accept_holds_the_withdrawal_until_it_is_done(run_pass, monkeypatch):
    run_pass.seed(_row())
    run_pass(T1, [_pane("other", 5)], _row())
    monkeypatch.setattr(interrupted, "any_accepting", lambda: True)
    assert run_pass(T2, [_pane(), _pane("other", 5)], _row())["state"] == OFFER_OPEN
    monkeypatch.setattr(interrupted, "any_accepting", lambda: False)
    assert run_pass(T2, [_pane(), _pane("other", 5)], _row())["state"] == OFFER_SUPERSEDED


@pytest.mark.parametrize("panes, offered", [([_pane()], False), ([_pane("other", 5)], True)])
def test_the_first_pass_after_a_server_start_uses_the_same_rule(run_pass, tmp_path, monkeypatch, panes, offered):
    run_pass.seed(_row())
    monkeypatch.setattr(task, "measure", lambda *a, **k: _measured(panes, [_row()]))
    task.boot_pass(tmp_path, None, "cloude", tmp_path / "db", [])
    offer = store.load_journal(tmp_path).journal.get("offer")
    assert bool(offer and offer["state"] == OFFER_OPEN) is offered
