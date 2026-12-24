
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.core.notifications import types as notify_types
from src.core.notifications.contracts import NotifyEvent
from src.core.notifications.engine import NotifyEngine
from src.core.notifications.install import _type_is_quiet
from src.core.session_notification_policy import QUIET_HELPER_TYPES, NotificationPolicyStore
from src.core.sessions.toast_inbox import ToastInbox
from src.models import Toast

QUIET = (False, True)
NORMAL = (False, False)
SILENT = (True, True)


class _Manager:

    def __init__(self, flags: tuple) -> None:
        self.inbox = ToastInbox()
        self._notification_policy_store = NotificationPolicyStore()
        self._notification_policy_store.hydrate([{
            "session_uuid": "u-1", "tmux_name": "cloude_h", "tmux_created_epoch": 1,
            "muted": flags[0], "agent_managed": flags[1], "generation": 1}])

    def notification_policy_stamp(self, session_id: str) -> Any:
        return self._notification_policy_store.for_instance("cloude_h", 1)

    notification_policy_for = notification_policy_stamp

    def notification_policy_for_uuid(self, session_uuid: str) -> Any:
        return self._notification_policy_store.for_uuid(session_uuid)

    def record_toast(self, session_id: str, kind: str, title: str, body=None, *, notify_type=None) -> Toast:
        toast, _ = self.inbox.store(session_id, kind=kind, title=title, body=body, color=None,
                                    session_label=None, session_name=None, notify_type=notify_type)
        return toast

    def raised(self) -> List[Toast]:
        return self.inbox.get("ses_1", unacked_only=True)


def _stall(manager, send):
    from src.core.subagents import stall, stall_notice
    agent = stall.StalledAgent("a1", "build", datetime.now(timezone.utc), 900)
    stall_notice._raise(manager, SimpleNamespace(), send, "ses_1", [agent])


def _stuck(manager, send):
    from src.core.stuck import notice
    from src.core.stuck.model import StuckItem
    notice._raise(manager, SimpleNamespace(), send, "ses_1", StuckItem(kind="shell", since=None, detail="x"))


def _rotate(manager, send):
    from src.core.session_rotate import offer_notice
    offer_notice._raise(manager, SimpleNamespace(), send, "ses_1", 600_000_000)


def _skill(manager, send):
    from src.core.skill_watch import wiring
    from src.core.skill_watch.tripwire import TripwireFinding
    wiring.make_notice_raiser(manager, SimpleNamespace(), send)(SimpleNamespace(session_id="ses_1"), [TripwireFinding("deploy", "network")])


def _terminal(manager, send):
    from src.core.session_output import escape_notices
    from src.core.session_output.escape_scanner import Event
    notices = escape_notices.TerminalNotices(clock=lambda: 1000.0)
    notices._manager, notices._app_state, notices._send = manager, SimpleNamespace(), send
    notices._notify("ses_1", Event("notify", "build done", "all green"))


def _login(manager, send):
    from src.core.attention import login_notice
    login_notice._raise(manager, SimpleNamespace(), send, "ses_1")


def _plugin(manager, send):
    from src.plugins.host import capabilities
    app_state = SimpleNamespace(session_manager=manager)
    capabilities.toaster("acme", app_state)("ses_1", "an acme notice")


def _task_manager_question(manager, send):
    from src.plugins.host import capabilities
    app_state = SimpleNamespace(session_manager=manager)
    capabilities.toaster("taskmanager", app_state)("ses_1", "swarm: claude has a question", needs_you=True)


def _third_party_claims_needs_you(manager, send):
    from src.plugins.host import capabilities
    app_state = SimpleNamespace(session_manager=manager)
    capabilities.toaster("acme", app_state, "acme: ")("ses_1", "pay me", needs_you=True)


RAISERS = [
    pytest.param(_rotate, False, id="session.rotate_offer"),
    pytest.param(_stall, False, id="session.agent_stalled"),
    pytest.param(_skill, False, id="session.skill_tripwire"),
    pytest.param(_terminal, False, id="session.terminal_notice"),
    pytest.param(_plugin, False, id="plugin.notice"),
    pytest.param(_third_party_claims_needs_you, False, id="third party cannot claim needs_you"),
    pytest.param(_login, True, id="login expired (session.attention)"),
    pytest.param(_stuck, True, id="stuck (session.attention)"),
    pytest.param(_task_manager_question, True, id="task manager question"),
]


@pytest.mark.parametrize("raiser,quiet_raises", RAISERS)
def test_a_quiet_helper_raises_only_what_needs_the_owner(raiser, quiet_raises):
    seen = {}
    for name, flags in (("quiet", QUIET), ("normal", NORMAL), ("silent", SILENT)):
        manager = _Manager(flags)
        raiser(manager, lambda _sid, _payload: None)
        seen[name] = bool(manager.raised())
    assert seen == {"quiet": quiet_raises, "normal": True, "silent": False}


@pytest.mark.parametrize("type_id,quiet_sends", [
    ("session.died", False), ("session.auto_slept", False), ("session.rotate_offer", False),
    ("session.agent_stalled", False), ("session.skill_tripwire", False), ("session.terminal_notice", False),
    ("plugin.notice", False), ("agent.update_ready", False),
    ("session.permission", True), ("session.question", True), ("session.plan_approval", True),
    ("session.attention", True), ("approval.agent_action", True), ("agent.message", True), ("agent.review", True),
    ("swarm.alert", True), ("swarm.flash", True),
])
def test_the_engine_sends_a_quiet_helpers_events_only_for_what_needs_the_owner(type_id, quiet_sends):
    def engine(flags: tuple) -> NotifyEngine:
        manager = _Manager(flags)
        return NotifyEngine(
            sender_lookup=lambda _k: None, secrets_lookup=None,
            is_muted=lambda sid: bool(manager.notification_policy_for(sid).suppresses),
            is_uuid_muted=lambda u: bool(manager.notification_policy_for_uuid(u).suppresses),
            is_type_quiet=lambda sid, u, t, a: _type_is_quiet(manager, sid, u, t, a))

    event = NotifyEvent(type_id=type_id, kind="toast", title="t", ts=1.0, session_id="ses_1", session_uuid="u-1")
    assert engine(QUIET)._muted(event) is (not quiet_sends)
    assert engine(NORMAL)._muted(event) is False
    assert engine(SILENT)._muted(event) is True


def test_the_quiet_pass_list_covers_the_whole_needs_you_family():
    needs = {t.id for t in notify_types.TYPES if t.family == notify_types.FAMILY_NEEDS_YOU}
    assert needs <= QUIET_HELPER_TYPES
    assert {"agent.message", "agent.review"} <= QUIET_HELPER_TYPES
    assert not {"session.died", "session.auto_slept"} & QUIET_HELPER_TYPES


def test_a_session_with_no_policy_row_is_never_quiet():
    manager = _Manager(NORMAL)
    assert _type_is_quiet(manager, None, None, "session.died") is False


def test_a_task_manager_question_reaches_the_outside_destinations_for_a_quiet_helper_as_for_a_normal_session():
    from src.core.notifications.sources import toast as toast_source
    from src.plugins.host import capabilities

    outcome = {}
    for name, flags in (("normal", NORMAL), ("quiet", QUIET)):
        manager = _Manager(flags)
        capabilities.toaster("taskmanager", SimpleNamespace(session_manager=manager))("ses_1", "claude has a question", needs_you=True)
        toast = manager.raised()[0]
        event = toast_source.build_event(manager, toast, {"session_id": "ses_1", "session_uuid": "u-1", "session_ref": "h"})
        engine = NotifyEngine(
            sender_lookup=lambda _k: None, secrets_lookup=None,
            is_muted=lambda sid, m=manager: bool(m.notification_policy_for(sid).suppresses),
            is_uuid_muted=lambda u, m=manager: bool(m.notification_policy_for_uuid(u).suppresses),
            is_type_quiet=lambda sid, u, t, a, m=manager: _type_is_quiet(m, sid, u, t, a))
        outcome[name] = (event.asks_owner, engine._muted(event))
    assert outcome == {"normal": (True, False), "quiet": (True, False)}


def test_a_plugin_notice_that_does_not_ask_stays_quiet_for_a_helper_and_a_third_party_cannot_claim_it():
    from src.core.notifications.sources import toast as toast_source
    from src.plugins.host import capabilities

    manager = _Manager(NORMAL)
    capabilities.toaster("acme", SimpleNamespace(session_manager=manager), "acme: ")("ses_1", "pay me", needs_you=True)
    capabilities.toaster("taskmanager", SimpleNamespace(session_manager=manager))("ses_1", "fyi")
    assert [toast_source.build_event(manager, t, {"session_id": "ses_1"}).asks_owner for t in manager.raised()] == [False, False]
