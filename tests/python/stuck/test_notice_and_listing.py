
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, List

from src.api.parked_work_listing import stuck_for
from src.core.attention.listing_marks import marks_stamp
from src.core.stuck import constants as C
from src.core.stuck.model import StuckItem, agent_identity
from src.core.stuck.notice import make_stuck_notice_raiser
from src.models import Toast

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


class _Policy:
    def __init__(self, suppresses: bool) -> None:
        self.suppresses = suppresses


class _Manager:
    def __init__(self, muted: bool = False) -> None:
        self._notification_policy_store = object()
        self.muted, self.toasts = muted, []

    def notification_policy_stamp(self, session_id: str) -> _Policy:
        return _Policy(self.muted)

    def record_toast(self, **kw: Any) -> Toast:
        self.toasts.append(kw)
        return Toast(id=f"t{len(self.toasts)}", session_id=kw["session_id"], kind=kw["kind"], title=kw["title"],
                     body=kw["body"], created_at=datetime.now(timezone.utc))


def item(ident: str, kind: str = C.KIND_LONG_SHELL) -> StuckItem:
    return StuckItem(kind, NOW, "make build", (7,), ident, "make " + ident)


def obs(items) -> Any:
    return SimpleNamespace(evidence=SimpleNamespace(stuck=items))


def test_one_toast_per_item_not_per_poll_and_again_after_it_ends():
    manager, sent = _Manager(), []
    raiser = make_stuck_notice_raiser(manager, None, lambda sid, payload: sent.append(sid), alerts_on=lambda: True)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, obs(()))
    raiser(target, obs((item("a"),)))
    raiser(target, obs((item("a"),)))
    raiser(target, obs(None))
    raiser(target, obs((item("a"),)))
    assert len(manager.toasts) == 1 and sent == ["ses_1"]
    assert (manager.toasts[0]["notify_type"], manager.toasts[0]["kind"]) == ("session.attention", "Notification")
    raiser(target, obs((item("a"), item("b"))))
    assert len(manager.toasts) == 2
    raiser(target, obs(()))
    raiser(target, obs((item("a"),)))
    assert len(manager.toasts) == 3


def test_a_stalled_agent_is_listed_but_not_toasted_twice():
    manager = _Manager()
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: True)
    raiser(SimpleNamespace(session_id="ses_1"), obs(()))
    raiser(SimpleNamespace(session_id="ses_1"), obs((item("stalled:a1", C.KIND_STALLED_AGENT),)))
    assert manager.toasts == []


def test_a_muted_session_is_not_told_and_unmuting_does_not_replay():
    manager = _Manager(muted=True)
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: True)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, obs(()))
    raiser(target, obs((item("a"),)))
    manager.muted = False
    raiser(target, obs((item("a"),)))
    assert manager.toasts == []


def _info(family: Any = None) -> Any:
    return SimpleNamespace(agent_family=family, session=SimpleNamespace(id="ses_1"))


class _Watcher:
    def __init__(self, evidence: Any) -> None:
        self.evidence = evidence

    def observation_for(self, session_id: str, now: Any = None) -> Any:
        return SimpleNamespace(evidence=self.evidence, stale=False, observed_at=NOW)


def test_listing_distinguishes_not_measured_from_measured_nothing(monkeypatch):
    import src.api.parked_work_listing as listing

    monkeypatch.setattr(listing, "fresh_claude_observation",
                        lambda watcher, info, now: None if watcher is None else watcher.observation_for("x"))
    assert stuck_for(None, _info(), NOW) is None
    assert stuck_for(_Watcher(SimpleNamespace(stuck=None)), _info(), NOW) is None
    assert stuck_for(_Watcher(SimpleNamespace(stuck=())), _info(), NOW) == []
    got = stuck_for(_Watcher(SimpleNamespace(stuck=(item("a"),))), _info(), NOW)
    assert [(g.kind, g.since, g.detail, g.pids) for g in got] == [("long_shell", "2026-12-11T12:00:00Z", "make build", [7])]


def test_the_listing_stamp_moves_when_something_gets_stuck():
    def stamp(stuck: Any) -> Any:
        return marks_stamp(SimpleNamespace(stuck=stuck))

    assert stamp(()) != stamp((item("a"),))
    assert stamp(None) != stamp(())
    assert stamp((item("a"),)) == stamp((item("a"),))


def test_a_restart_toasts_nothing_for_what_already_stood():
    manager = _Manager()
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: True)
    for sid in ("ses_1", "ses_2"):
        raiser(SimpleNamespace(session_id=sid), obs(None))
        raiser(SimpleNamespace(session_id=sid), obs((item("a"), item("b"))))
    assert manager.toasts == []
    raiser(SimpleNamespace(session_id="ses_1"), obs((item("a"), item("b"), item("c"))))
    assert len(manager.toasts) == 1


def test_the_memo_of_a_session_that_is_gone_is_dropped():
    from src.core.stuck.notice import FORGET_AFTER_SECONDS

    manager, clock = _Manager(), SimpleNamespace(t=0.0)
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, clock=lambda: clock.t, alerts_on=lambda: True)
    raiser(SimpleNamespace(session_id="ses_1"), obs(()))
    raiser(SimpleNamespace(session_id="ses_1"), obs((item("a"),)))
    assert len(manager.toasts) == 1
    clock.t = FORGET_AFTER_SECONDS + 1
    raiser(SimpleNamespace(session_id="ses_2"), obs(()))
    raiser(SimpleNamespace(session_id="ses_1"), obs((item("a"),)))
    assert len(manager.toasts) == 1


def test_the_listing_stamp_moves_when_the_detail_or_pids_change():
    def stamp(detail: str, pids: Any) -> Any:
        return marks_stamp(SimpleNamespace(stuck=(StuckItem("long_shell", NOW, detail, pids, "a", ""),)))

    assert stamp("make", (7,)) != stamp("make again", (7,))
    assert stamp("make", (7,)) != stamp("make", (7, 8))


def test_an_expected_item_is_never_toasted_and_undoing_it_does_not_replay_it():
    manager, marked = _Manager(), set()
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, is_expected=lambda sid, it: it.ident in marked, alerts_on=lambda: True)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, obs(()))
    marked.add("a")
    raiser(target, obs((item("a"), item("b"))))
    assert [t["body"] for t in manager.toasts] == ["make build. nothing was stopped. open the session to review it."]
    marked.clear()
    raiser(target, obs((item("a"), item("b"))))
    assert len(manager.toasts) == 1


def test_a_marked_stalled_agent_raises_no_stall_toast_and_undo_does_not_replay_it():
    from src.core.subagents.stall import StalledAgent
    from src.core.subagents.stall_notice import agent_stuck_key, make_stall_notice_raiser

    agent = StalledAgent("a1", "nightly listener", NOW, 1200)
    manager, marked = _Manager(), {agent_stuck_key(agent)}
    raiser = make_stall_notice_raiser(manager, None, lambda *_a: None, lambda sid, a: agent_stuck_key(a) in marked)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, [agent])
    assert manager.toasts == []
    marked.clear()
    raiser(target, [agent])
    assert manager.toasts == []


def test_the_stalled_agent_key_is_the_one_its_stuck_item_carries():
    from src.core.subagents.stall import StalledAgent
    from src.core.subagents.stall_notice import agent_stuck_key

    agent = StalledAgent("a1", "nightly listener", NOW, 1200)
    as_item = StuckItem(C.KIND_STALLED_AGENT, NOW, "nightly listener", (), "stalled:a1", "nightly listener", agent_identity("a1"))
    assert agent_stuck_key(agent) == as_item.key


def test_the_listing_row_drops_expected_items_and_counts_them(tmp_path, monkeypatch):
    import src.api.parked_work_listing as listing
    from src.core.stuck import expected
    from src.core.stuck.expected_store import ExpectedStore

    store = ExpectedStore(tmp_path / "e.db")
    monkeypatch.setattr(expected, "_STORE", store)
    quiet, loud = item("a"), StuckItem(C.KIND_SLEEP_LOOP, NOW, "poll", (8,), "b", "poll loop")
    monkeypatch.setattr(listing, "fresh_claude_observation", lambda w, i, n: obs((quiet, loud)))
    info = SimpleNamespace(agent_family=None, session=SimpleNamespace(id="ses_1"), session_uuid="u1")
    assert [i.kind for i in listing.stuck_for(None, info, NOW)] == [C.KIND_LONG_SHELL, C.KIND_SLEEP_LOOP]
    assert listing.stuck_expected_for(listing.stuck_view_for(None, info, NOW)) == 0
    store.mark("u1", quiet, NOW)
    view = listing.stuck_view_for(None, info, NOW)
    assert [i.kind for i in listing.stuck_for(None, info, NOW)] == [C.KIND_SLEEP_LOOP]
    assert listing.stuck_expected_for(view) == 1
    nothing_else = SimpleNamespace(agent_family=None, session=SimpleNamespace(id="ses_2"), session_uuid="u2")
    assert len(listing.stuck_for(None, nothing_else, NOW)) == 2
    monkeypatch.setattr(listing, "fresh_claude_observation", lambda w, i, n: obs(None))
    assert listing.stuck_for(None, info, NOW) is None and listing.stuck_expected_for(listing.stuck_view_for(None, info, NOW)) is None


def test_an_unreadable_store_leaves_every_item_and_the_count_unmeasured(tmp_path, monkeypatch):
    import src.api.parked_work_listing as listing
    from src.core.stuck import expected
    from src.core.stuck.expected_store import ExpectedStore

    bad = tmp_path / "e.db"
    bad.mkdir()
    monkeypatch.setattr(expected, "_STORE", ExpectedStore(bad))
    monkeypatch.setattr(listing, "fresh_claude_observation", lambda w, i, n: obs((item("a"),)))
    info = SimpleNamespace(agent_family=None, session=SimpleNamespace(id="ses_1"), session_uuid="u1")
    view = listing.stuck_view_for(None, info, NOW)
    assert len(view.active) == 1 and listing.stuck_expected_for(view) is None


def test_a_dead_peer_link_cannot_vouch_for_the_expected_count_or_the_stuck_list():
    from src.core.federation import peer_listing
    from src.models import SessionInfo

    row = SessionInfo.model_construct(stuck=[], stuck_expected=2)
    assert peer_listing._shown([row], "up")[0].stuck_expected == 2
    shown = peer_listing._shown([row], "disconnected")[0]
    assert shown.stuck is None and shown.stuck_expected is None


def test_optional_alerts_off_toasts_nothing_and_turning_on_does_not_dump_what_already_stands():
    manager, on = _Manager(), {"v": False}
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: on["v"])
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, obs(()))
    raiser(target, obs((item("a"),)))
    assert manager.toasts == []
    on["v"] = True
    raiser(target, obs((item("a"),)))
    assert manager.toasts == []
    raiser(target, obs((item("a"), item("b"))))
    assert len(manager.toasts) == 1


def test_the_default_is_off_with_no_app_state():
    manager = _Manager()
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, obs(()))
    raiser(target, obs((item("a"),)))
    assert manager.toasts == []


def test_optional_alerts_off_remembers_items_past_the_per_pass_cap_too():
    manager, on = _Manager(), {"v": False}
    raiser = make_stuck_notice_raiser(manager, None, lambda *_a: None, alerts_on=lambda: on["v"])
    target = SimpleNamespace(session_id="ses_1")
    many = tuple(item(f"i{n}") for n in range(C.MAX_ITEMS + 5))
    raiser(target, obs(()))
    raiser(target, obs(many))
    on["v"] = True
    raiser(target, obs(many))
    raiser(target, obs(many))
    assert manager.toasts == []
