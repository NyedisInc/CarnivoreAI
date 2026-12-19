from __future__ import annotations

from src.core.account_switch import resume_after_restart
from src.core.notifications import contracts, copy
from src.core.notifications.kind_specs import get_kind


def test_a_failed_resume_has_its_own_true_words(monkeypatch):
    events: list = []
    monkeypatch.setattr(contracts, "emit", events.append)
    resume_after_restart._tell_owner("Cobalt-2", "refused")
    assert len(events) == 1
    rendered = copy.render(events[0], get_kind("slack"), details_on=False)
    assert rendered.title == "restarted session needs you"
    assert rendered.body == ("Cobalt-2 was restarted, but the message telling it to carry on could not be typed in. "
                             "it is waiting at its prompt, so open it and tell it to continue.")
    assert "limit" not in rendered.title + rendered.body
