
from __future__ import annotations

import pytest

from src.core import session_journal_store as store
from src.core.mass_death import interrupted, quiet_reopen, resume
from src.core.session_journal_observe import PaneFacts, observe, was_working_of
from src.core.session_restore_offer import build_offer
from src.core.ui_preferences.values import UiPreferenceValues
from tests.test_restore_offer_routes import ROWS, T0, _row, env  # noqa: F401


@pytest.fixture()
def typed(monkeypatch):
    sent = []
    monkeypatch.setattr(resume, "_schedule_note", lambda app_state, name, text: sent.append((name, text)))
    return sent


def _two_selectable(client, sd, working, shell_c=False):
    from src.api import restore_offer_routes

    m = restore_offer_routes.measure()
    m.rows = [*m.rows, dict(_row("C", "cloude_c", "cccccccc-0000-0000-0000-000000000003"),
                            **({"agent_family": "shell"} if shell_c else {}))]
    loaded = store.load_journal(sd).journal
    offer = loaded["offer"]
    offer["candidates"] = [dict(c, was_working=working.get(c["session_uuid"])) for c in offer["candidates"]
                           if c["session_uuid"] == "A"] + [
        {"session_uuid": "C", "instance": "cloude_c@5", "tmux_name": "cloude_c", "tmux_epoch": 5, "title": "cloude_c",
         "folder": "/w", "observed_flags": ["--chrome", "--dangerously-skip-permissions"], "source": "record",
         "was_working": working.get("C")}]
    store.save_journal(sd, loaded)
    return offer["id"]


def _accept(client, offer_id, **extra):
    return client.post("/api/v1/sessions/restore-offer/accept", json={
        "offer_id": offer_id, "sessions": [{"session_uuid": u, "agent_type": "claude-chrome"} for u in ("A", "C")], **extra})


def test_accept_notes_each_reopened_session_and_marks_who_was_working(env, typed):  # noqa: F811
    client, sd, _calls = env
    offer_id = _two_selectable(client, sd, {"A": True})
    shown = {s["session_uuid"]: s["was_working"] for s in client.get("/api/v1/sessions/restore-offer").json()["sessions"]}
    assert shown["A"] is True and shown["C"] is None, "an unmeasured session stays null, never false"
    res = _accept(client, offer_id)
    assert res.status_code == 200, res.text
    results = {r["session_uuid"]: r for r in res.json()["results"]}
    assert results["A"]["was_working"] is True and results["C"]["was_working"] is None
    assert results["A"]["interruption_note"] and results["C"]["interruption_note"]
    assert len(typed) == 2 and {t[0] for t in typed} == {"carnivore_a"}
    assert typed[0][1] == interrupted.note_for(True) and typed[1][1] == interrupted.note_for(None)
    assert interrupted.note_for(True) != interrupted.note_for(None) != interrupted.NOTE_KEY_QUIET


def test_unticked_notify_sends_nothing(env, typed):  # noqa: F811
    client, sd, _calls = env
    res = _accept(client, _two_selectable(client, sd, {"A": True}), notify_interrupted=False)
    assert typed == []
    assert all(r["interruption_note"] is False for r in res.json()["results"])


def test_was_working_is_true_false_or_unknown_never_idle_by_default():
    assert [was_working_of(s) for s in ("working", "working_subagent", "idle", None, "unknown", "question", "dead")] == [
        True, True, False, None, None, None, None]
    pane = PaneFacts(name="cloude_x", epoch=5)
    out = observe({}, listing_ok=True, listing_complete=True, panes=[pane],
                  rows_by_instance={("cloude_x", 5): {"session_uuid": "u", "activity_state": "working"}},
                  groups={}, now_iso=T0)
    assert out.journal["sessions"]["cloude_x@5"]["was_working"] is True


def _open_offer(was_working):
    cands = [{"session_uuid": "A", "instance": "cloude_a@5", "tmux_name": "cloude_a", "was_working": was_working},
             {"session_uuid": "B", "instance": "cloude_b@5", "tmux_name": "cloude_b", "was_working": None}]
    return {"offer": build_offer(cands, reason="reboot", now_iso=T0, boot_epoch=9, previous_boot_epoch=1)}


def test_a_session_back_without_the_screen_is_handed_over_once():
    journal = _open_offer(True)
    rows = [dict(ROWS[0], tmux_name="carnivore_a", tmux_created_epoch=77)]
    taken = quiet_reopen.take(journal, rows, {("carnivore_a", 77)}, T0)
    assert taken == [("carnivore_a", True)]
    assert [c["session_uuid"] for c in journal["offer"]["candidates"]] == ["B"]
    assert quiet_reopen.take(journal, rows, {("carnivore_a", 77)}, T0) == [], "taken once, never again"


def test_the_accepts_own_sessions_and_a_closed_offer_are_left_alone():
    journal = _open_offer(True)
    rows = [dict(ROWS[0], tmux_name="carnivore_a", tmux_created_epoch=77)]
    with interrupted.accepting(journal["offer"]["id"]):
        assert quiet_reopen.take(journal, rows, {("carnivore_a", 77)}, T0) == []
    journal["offer"]["state"] = "declined"
    assert quiet_reopen.take(journal, rows, {("carnivore_a", 77)}, T0) == []


def test_the_boot_note_preference_defaults_on_and_only_false_turns_it_off(typed):
    assert interrupted.notes_enabled(lambda: {}) is True
    assert interrupted.notes_enabled(lambda: {interrupted.PREF_FIELD: None}) is True
    assert interrupted.notes_enabled(lambda: {interrupted.PREF_FIELD: False}) is False
    off = interrupted.quiet_reopen_handler(object(), lambda: {interrupted.PREF_FIELD: False})
    off([("carnivore_a", True)])
    assert typed == []
    interrupted.quiet_reopen_handler(object(), lambda: {})([("carnivore_a", True)])
    assert typed == [("carnivore_a", interrupted.note_for(True))]
    with pytest.raises(ValueError):
        UiPreferenceValues(interruption_note_on_reopen="no")


def test_any_accept_in_flight_holds_the_quiet_pass_even_under_a_new_offer_id():
    journal = _open_offer(True)
    rows = [dict(ROWS[0], tmux_name="carnivore_a", tmux_created_epoch=77)]
    with interrupted.accepting("the-id-the-accept-started-with"):
        assert quiet_reopen.take(journal, rows, {("carnivore_a", 77)}, T0) == []
    assert quiet_reopen.take(journal, rows, {("carnivore_a", 77)}, T0) == [("carnivore_a", True)]


def test_notes_wait_for_the_settle_so_a_failed_accept_notes_nothing(env, typed, monkeypatch):  # noqa: F811
    from src.api import restore_offer_routes

    async def boom(*a, **k):
        raise RuntimeError("startup check failed")

    monkeypatch.setattr(restore_offer_routes, "_flag_startup_prompts", boom)
    client, sd, _calls = env
    offer_id = _two_selectable(client, sd, {"A": True})
    with pytest.raises(RuntimeError):
        _accept(client, offer_id)
    assert typed == []
    assert store.load_journal(sd).journal["offer"]["state"] == "open"


def test_a_shell_row_is_not_marked_noted(env, typed):  # noqa: F811
    client, sd, _calls = env
    res = _accept(client, _two_selectable(client, sd, {"A": True}, shell_c=True))
    assert res.status_code == 200, res.text
    results = {r["session_uuid"]: r for r in res.json()["results"]}
    assert results["A"]["interruption_note"] is True and results["C"]["interruption_note"] is False
    assert len(typed) == 1


def test_a_status_flip_alone_does_not_force_a_journal_write():
    pane = PaneFacts(name="cloude_x", epoch=5)
    row = {"session_uuid": "u", "activity_state": "idle"}
    first = observe({}, listing_ok=True, listing_complete=True, panes=[pane], rows_by_instance={("cloude_x", 5): row},
                    groups={}, now_iso=T0)
    flipped = observe(first.journal, listing_ok=True, listing_complete=True, panes=[pane],
                      rows_by_instance={("cloude_x", 5): dict(row, activity_state="working")}, groups={}, now_iso=T0)
    assert flipped.changed is False
    assert flipped.journal["sessions"]["cloude_x@5"]["was_working"] is True, "the fresh value still rides the next normal write"


@pytest.mark.parametrize("measured_at, expected", [("2026-09-23T09:59:50Z", False), ("2026-09-23T09:56:00Z", None)])
def test_was_working_is_reported_only_when_measured_within_a_pass_of_the_loss(measured_at, expected):
    from src.core.session_restore_offer import offer_candidates

    entry = {"session_uuid": "A", "tmux_name": "cloude_a", "tmux_epoch": 5, "state": "gone", "gone_reason": "absent_from_listing",
             "gone_at": "2026-09-23T10:00:00Z", "was_working": False, "was_working_at": measured_at}
    row = dict(ROWS[0], tmux_name="cloude_a", tmux_created_epoch=5)
    out = offer_candidates({"sessions": {"cloude_a@5": entry}}, [row], live_instances=set(), now_iso="2026-09-23T10:00:30Z")
    assert out[0]["was_working"] is expected


def _reboot_candidate(activity):
    from src.core.session_journal_store import iso_to_epoch
    from src.core.session_restore_offer import offer_candidates

    entry = {"session_uuid": "A", "tmux_name": "cloude_a", "tmux_epoch": 5, "state": "live", "was_working": False,
             "was_working_at": "2026-09-23T08:00:00Z"}
    row = dict(ROWS[0], tmux_name="cloude_a", tmux_created_epoch=5)
    return offer_candidates({"sessions": {"cloude_a@5": entry}}, [row], live_instances=set(),
                            now_iso="2026-09-23T12:00:00Z", activity=activity,
                            boot_epoch=int(iso_to_epoch("2026-09-23T10:00:30Z")))[0]["was_working"]


def test_a_reboot_reads_was_working_from_the_sidecars_last_pass(tmp_path):
    from src.core.mass_death import activity_sidecar

    live = {"cloude_a@5": {"state": "live", "was_working": True, "was_working_at": "2026-09-23T09:59:40Z"}}
    assert activity_sidecar.record(tmp_path, "2026-09-23T10:00:00Z", live)
    assert _reboot_candidate(activity_sidecar.load(tmp_path)) is True
    activity_sidecar.record(tmp_path, "2026-09-23T10:00:00Z", {"cloude_a@5": dict(live["cloude_a@5"], was_working_at="2026-09-23T09:50:00Z")})
    assert _reboot_candidate(activity_sidecar.load(tmp_path)) is None, "measured 10 minutes before the last pass is unknown"


def test_a_missing_or_unreadable_sidecar_is_unknown(tmp_path):
    from src.core.mass_death import activity_sidecar

    assert activity_sidecar.load(tmp_path) == {} and _reboot_candidate(activity_sidecar.load(tmp_path)) is None
    activity_sidecar.path_for(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    activity_sidecar.path_for(tmp_path).write_text("{not json")
    assert activity_sidecar.load(tmp_path) == {} and _reboot_candidate(activity_sidecar.load(tmp_path)) is None


def _bounded(last_pass, now, boot_epoch):
    from src.core.mass_death import activity_sidecar
    from src.core.session_journal_store import iso_to_epoch
    from src.core.session_restore_offer import offer_candidates

    entry = {"session_uuid": "A", "tmux_name": "cloude_a", "tmux_epoch": 5, "state": "live"}
    activity = {"last_pass_at": last_pass, "sessions": {"cloude_a@5": {"was_working": True, "at": last_pass}}}
    row = dict(ROWS[0], tmux_name="cloude_a", tmux_created_epoch=5)
    assert activity_sidecar and iso_to_epoch(now)
    return offer_candidates({"sessions": {"cloude_a@5": entry}}, [row], live_instances=set(), now_iso=now,
                            activity=activity, boot_epoch=boot_epoch)[0]["was_working"]


def test_the_loss_is_bounded_by_the_new_boot_so_a_days_old_sidecar_is_unknown():
    from src.core.session_journal_store import iso_to_epoch

    boot = int(iso_to_epoch("2026-12-03T16:33:19Z"))
    now = "2026-12-03T16:40:00Z"
    assert _bounded("2026-12-03T16:32:33Z", now, boot) is True, "the real 2026-12-03 case: 46 s before the boot"
    assert _bounded("2026-11-30T16:32:33Z", now, boot) is None, "3 days before the boot"
    assert _bounded("2026-12-03T16:30:00Z", "2026-12-03T16:40:00Z", None) is None, "no reboot, last pass 10 minutes ago"
