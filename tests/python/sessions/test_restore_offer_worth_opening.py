
from __future__ import annotations

import pytest

from src.api import restore_offer_routes as routes
from src.core import session_restore_eval as ev
from src.core.session_journal_measure import Measurement

NAME = "signal-fire"


def _measured(*rows):
    return Measurement(listing_ok=True, listing_complete=True, panes=[], writers=[], rows=list(rows), groups={}, rows_ok=True,
                       writers_ok=True)


def _row(uuid="S", name=NAME, **changes):
    return {"id": 1, "session_uuid": uuid, "tmux_name": name, "tmux_created_epoch": 1797094754, "origin": "adopted", "title": None,
            "agent_type": None, "agent_family": None, "claude_session_uuid": None, "working_dir": "/w", "archived_at": None,
            "lifecycle": "stopped", "lifecycle_source": "tmux_missing", **changes}


def _cand(uuid="S", name=NAME, **changes):
    return {"session_uuid": uuid, "instance": f"{name}@1797094754", "tmux_name": name, "tmux_epoch": 1797094754, "reason": "sessions_gone",
            "conversation_measured": None, "argv": None, "observed_flags": None, "agent_type": None, "folder": "/w", **changes}


@pytest.fixture
def answer(monkeypatch):
    def run(rows, cands, reason="sessions_gone"):
        offer = {"id": "o1", "state": "open", "reason": reason, "candidates": cands}
        monkeypatch.setattr(routes, "_open_offer", lambda _d: offer)
        monkeypatch.setattr(routes, "measure", lambda *a, **k: _measured(*rows))
        return routes._evaluated({"state_dir": None, "settings": None, "socket": "x", "db_path": None})
    return run


def test_the_live_case_does_not_open_by_itself_and_stays_readable(answer):
    res = answer([_row()], [_cand()])
    assert res["worth_opening"] is False
    assert [i["blocked"] for i in res["sessions"]] == ["presence_unmeasured"] and res["offer"]["id"] == "o1"


@pytest.mark.parametrize("row_changes, cand_changes", [
    ({"claude_session_uuid": "c-1"}, {}),
    ({}, {"conversation_measured": "c-2"}),
    ({}, {"argv": "claude --chrome"}),
    ({"agent_type": "claude"}, {}),
    ({}, {"observed_flags": ["--chrome"]}),
])
def test_a_row_that_cannot_be_reopened_but_shows_an_agent_still_opens(answer, row_changes, cand_changes):
    res = answer([_row(**row_changes)], [_cand(**cand_changes)])
    assert res["worth_opening"] is True and not res["sessions"][0]["selectable"]


def test_a_mix_with_one_reopenable_row_opens_and_lists_both(answer):
    shell = _row("T", "carnivore_t", agent_family="shell", agent_type="shell")
    res = answer([_row(), shell], [_cand(), _cand("T", "carnivore_t")])
    assert res["worth_opening"] is True and len(res["sessions"]) == 2 and res["sessions"][0]["session_uuid"] == "T"


def test_a_reboot_offer_with_only_agents_is_unchanged(answer):
    rows = [_row("A", "carnivore_a", agent_family="claude", agent_type="claude", claude_session_uuid="c-1")]
    res = answer(rows, [_cand("A", "carnivore_a", conversation_measured="c-1", agent_type="claude")], reason="reboot")
    assert res["worth_opening"] is True


def test_worth_opening_of_nothing_is_false():
    assert ev.worth_opening([]) is False


def test_an_adopted_agent_measured_in_the_pane_opens_even_with_nothing_recorded(answer):
    assert answer([_row()], [_cand(plain_terminal_measured=False)])["worth_opening"] is True
    for unknown in (None, "absent"):
        cand = _cand() if unknown == "absent" else _cand(plain_terminal_measured=None)
        assert answer([_row()], [cand])["worth_opening"] is False, "not measured is no sign by itself"
    assert answer([_row()], [_cand(plain_terminal_measured=True)])["worth_opening"] is False


def test_a_row_missing_candidate_with_only_a_measured_conversation_opens(answer):
    res = answer([], [_cand(conversation_measured="c-9")])
    assert res["sessions"][0]["blocked"] == "row_missing" and res["worth_opening"] is True
    assert answer([], [_cand()])["worth_opening"] is False


T0, T1 = "2026-12-13T13:40:00Z", "2026-12-13T13:51:00Z"


@pytest.fixture
def lose(tmp_path, monkeypatch):
    from src.core import session_journal_store as store
    from src.core import session_journal_task as task
    from src.core.session_journal_observe import PaneFacts, observe

    def run(plain, evaluate=None):
        row = _row()
        journal = observe(store.empty_journal(), listing_ok=True, listing_complete=True,
                          panes=[PaneFacts(name=NAME, epoch=1797094754, plain_terminal=plain)],
                          rows_by_instance={(NAME, 1797094754): row}, groups={}, now_iso=T0).journal
        store.save_journal(tmp_path, journal)
        sent = []
        monkeypatch.setattr(task.restore_source, "on_offered", lambda oid: sent.append(oid))
        monkeypatch.setattr(task, "measure", lambda *a, **k: _measured(row))
        monkeypatch.setattr(task.store, "now_iso", lambda: T1)
        if evaluate:
            monkeypatch.setattr(task, "evaluate_offer", evaluate)
        result = task.observe_pass(tmp_path, None, "cloude", tmp_path / "db", [])
        return store.load_journal(tmp_path).journal.get("offer"), sent, result
    return run


def _raises(exc):
    def fail(*_a, **_k):
        raise exc
    return fail


def test_an_adopted_agent_gone_sends_the_notice_and_the_offer_carries_the_measurement(lose):
    offer, sent, _ = lose(False)
    assert offer["candidates"][0]["plain_terminal_measured"] is False and sent == ["" + offer["id"]]


def test_the_live_signal_fire_case_stays_silent_but_readable(lose):
    assert lose(True)[0] is None
    offer, sent, _ = lose(None)
    assert offer and offer["state"] == "open" and sent == []


def test_a_failing_evaluation_sends_the_notice_and_the_pass_completes(lose):
    for exc in (OSError("claude.json unreadable"), ValueError("bad row")):
        offer, sent, result = lose(None, evaluate=_raises(exc))
        assert sent == [offer["id"]] and result.get("journal") != "unreadable"


def test_the_evaluation_runs_outside_the_journal_lock(lose):
    from src.core import session_journal_task as task
    seen = []
    def probe(offer, m):
        seen.append(task.JOURNAL_LOCK.locked())
        return []
    lose(None, evaluate=probe)
    assert seen == [False]
