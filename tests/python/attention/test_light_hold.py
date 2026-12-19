
from datetime import timedelta
from types import SimpleNamespace

import pytest

from src.core.attention.evidence import (
    REASON_NO_EVIDENCE, REASON_PERMISSION, REASON_REGISTRY_STALE, REASON_SHAPE_UNRECOGNIZED, REASON_TOOL, STATE_BUSY, STATE_DONE_IDLE,
    STATE_NEEDS_USER, STATE_UNKNOWN, TIER_NONE, TIER_PANE, TIER_REGISTRY, AttentionVerdict, EvidenceIdentity,
)
from src.core.attention.light_hold import HOLD_SECONDS, LightHold
from src.core.attention.resolve_rest import rest_refused
from src.core.attention.transcript_facts import FACTS_FOUND, FACTS_SHAPE_UNRECOGNIZED, TranscriptFacts
from tests.python.attention.light_hold_rig import START, Rig, answer, held_by_rig_clock, prompt, turn_end

BUSY = AttentionVerdict(STATE_BUSY, REASON_TOOL, TIER_REGISTRY)
IDLE = AttentionVerdict(STATE_DONE_IDLE, "turn_ended", TIER_REGISTRY)
REFUSED = AttentionVerdict(STATE_UNKNOWN, REASON_NO_EVIDENCE, TIER_REGISTRY, rest_unconfirmed=True)
TARGET = SimpleNamespace(key="cloude_a@1", session_id="ses_1")


class Unit:

    def __init__(self, **kwargs) -> None:
        self.now = 0.0
        self.hold = LightHold(clock=lambda: self.now, **kwargs)

    def feed(self, verdict, identity=None, target=TARGET):
        return self.hold.hold(target, SimpleNamespace(verdict=verdict, evidence=SimpleNamespace(identity=identity)))


@pytest.mark.parametrize("light", [BUSY, IDLE], ids=["held-busy", "held-done-idle"])
def test_refusal_after_a_measured_light_holds_it_then_expires_from_the_first_refusal(light):
    u = Unit()
    assert u.feed(light) is None
    for at in (1.0, 2.0, 3.0, 5.9):
        u.now = at
        held = u.feed(REFUSED)
        assert held is not None and held.verdict.state == light.state
    assert u.feed(REFUSED).left == pytest.approx(HOLD_SECONDS - 4.9)
    u.now = 1.0 + HOLD_SECONDS
    assert u.feed(REFUSED) is None


def test_the_clock_does_not_restart_after_expiry_and_stays_unknown_until_a_real_verdict():
    u = Unit()
    u.feed(BUSY)
    u.now = 1.0
    u.feed(REFUSED)
    for at in (7.0, 8.0, 100.0):
        u.now = at
        assert u.feed(REFUSED) is None
    assert u.feed(BUSY) is None
    u.now = 101.0
    assert u.feed(REFUSED) is not None


def test_no_earlier_measured_light_is_never_held():
    u = Unit()
    assert u.feed(REFUSED) is None
    u.feed(BUSY)
    u.feed(AttentionVerdict(STATE_UNKNOWN, REASON_REGISTRY_STALE, TIER_REGISTRY))
    assert u.feed(REFUSED) is None


@pytest.mark.parametrize("reason,tier", [(REASON_REGISTRY_STALE, TIER_REGISTRY), (REASON_SHAPE_UNRECOGNIZED, TIER_REGISTRY),
                                         (REASON_NO_EVIDENCE, TIER_NONE)])
def test_other_unknowns_are_not_held(reason, tier):
    u = Unit()
    u.feed(BUSY)
    assert u.feed(AttentionVerdict(STATE_UNKNOWN, reason, tier)) is None


def test_the_marker_is_set_only_on_the_unconfirmed_turn_end_refusal():
    transcript = lambda verdict: TranscriptFacts(verdict=verdict, detail="d")  # noqa: E731
    reading = SimpleNamespace(fresh=True, shell_note="")
    unconfirmed = rest_refused(SimpleNamespace(transcript=transcript(FACTS_FOUND)), reading)
    assert (unconfirmed.reason, unconfirmed.tier, unconfirmed.rest_unconfirmed) == (REASON_NO_EVIDENCE, TIER_REGISTRY, True)
    unreadable = rest_refused(SimpleNamespace(transcript=transcript(FACTS_SHAPE_UNRECOGNIZED)), reading)
    assert (unreadable.reason, unreadable.rest_unconfirmed) == (REASON_SHAPE_UNRECOGNIZED, False)
    stale = rest_refused(SimpleNamespace(transcript=transcript(FACTS_FOUND)), SimpleNamespace(fresh=False, shell_note=""))
    assert (stale.reason, stale.rest_unconfirmed) == (REASON_REGISTRY_STALE, False)


def test_a_real_verdict_ends_the_hold_and_a_held_question_is_the_question():
    u = Unit()
    u.feed(BUSY)
    u.now = 1.0
    assert u.feed(REFUSED).verdict.state == STATE_BUSY
    ask = AttentionVerdict(STATE_NEEDS_USER, REASON_PERMISSION, TIER_PANE)
    u.now = 2.0
    assert u.feed(ask) is None
    u.now = 3.0
    held = u.feed(REFUSED)
    assert (held.verdict.state, held.verdict.reason) == (STATE_NEEDS_USER, REASON_PERMISSION)


@pytest.mark.parametrize("after", [(None, "cloude_a", 1, 99, "conv-1"), (None, "cloude_a", 1, 9, "conv-2"), (None, "cloude_a", 2, 9, "conv-1")],
                         ids=["new-process", "new-conversation", "new-instance"])
def test_a_changed_process_instance_or_conversation_drops_the_hold(after):
    u = Unit()
    before = EvidenceIdentity(None, "cloude_a", 1, 9, "conv-1")
    u.feed(BUSY, before)
    u.now = 1.0
    assert u.feed(REFUSED, before) is not None
    assert u.feed(REFUSED, EvidenceIdentity(*after)) is None


def test_a_missing_identity_field_never_contradicts_a_known_one():
    u = Unit()
    u.feed(BUSY, EvidenceIdentity(None, "cloude_a", 1, None, None))
    u.now = 1.0
    assert u.feed(REFUSED, EvidenceIdentity(None, "cloude_a", 1, 9, "conv-1")) is not None


def test_a_light_older_than_the_hold_is_a_gap_in_reads_not_the_last_light():
    u = Unit()
    u.feed(BUSY)
    u.now = 120.0
    assert u.feed(REFUSED) is None


def test_forget_and_retain_clear_the_memory():
    u = Unit()
    u.feed(BUSY)
    u.hold.forget(TARGET.key)
    u.now = 1.0
    assert u.feed(REFUSED) is None
    u.feed(BUSY)
    u.hold.retain({"another"})
    assert u.feed(REFUSED) is None


def test_memory_is_bounded_and_keys_are_independent():
    u = Unit(max_keys=3)
    for n in range(10):
        u.feed(BUSY, target=SimpleNamespace(key="k%d" % n, session_id="s"))
    assert len(u.hold._memory) == 3
    assert u.feed(REFUSED, target=SimpleNamespace(key="k0", session_id="s")) is None
    assert u.feed(REFUSED, target=SimpleNamespace(key="k9", session_id="s")) is not None


def script_turn_end(rig: Rig, seconds_after_start: float) -> None:
    end = START + timedelta(seconds=seconds_after_start)
    rig.records = [prompt(end - timedelta(seconds=30)), answer(end - timedelta(seconds=1)), turn_end(end)]
    rig.status, rig.status_since = "idle", end


def start_busy(rig: Rig) -> None:
    rig.records = [prompt(START - timedelta(seconds=30)), answer(START - timedelta(seconds=1))]
    rig.status, rig.status_since = "busy", START - timedelta(seconds=30)
    assert rig.tick(0).verdict.state == STATE_BUSY


def run_blip(tmp_path, hold):
    rig = Rig(tmp_path, hold=hold)
    start_busy(rig)
    script_turn_end(rig, 0.5)
    seen = []
    for _ in range(6):
        obs = rig.tick(1.0)
        seen.append((obs.verdict.state, obs.painted.state))
    return rig, seen


def test_the_light_is_held_but_the_raw_verdict_toasts_and_unread_are_exactly_those_of_no_hold(tmp_path):
    held_rig, held = run_blip(tmp_path, held_by_rig_clock)
    plain_rig, plain = run_blip(tmp_path, None)
    assert [raw for raw, _ in held] == [raw for raw, _ in plain] == [STATE_UNKNOWN] * 3 + [STATE_DONE_IDLE] * 3
    assert [shown for _, shown in plain] == [raw for raw, _ in plain]
    assert [shown for _, shown in held] == [STATE_BUSY] * 3 + [STATE_DONE_IDLE] * 3
    assert (held_rig.toasts, held_rig.unread) == (plain_rig.toasts, plain_rig.unread) == ([], 1)


def test_missed_cycles_paint_unknown_over_a_held_light(tmp_path):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    start_busy(rig)
    script_turn_end(rig, 0.5)
    assert rig.tick(1.0).painted.state == STATE_BUSY
    rig.now += timedelta(seconds=600)
    stale = rig.watcher.observation_for("ses_light", rig.now)
    assert stale.stale and stale.painted.state == STATE_UNKNOWN and stale.light_verdict is None


def test_unreadable_passes_then_a_refusal_do_not_paint_the_light_from_before_the_gap(tmp_path):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    start_busy(rig)
    good = rig.watcher._read_evidence
    rig.watcher._read_evidence = lambda _t, _n: None
    for _ in range(300):
        rig.now += timedelta(seconds=2.0)
        import asyncio
        asyncio.run(rig.watcher.tick_once())
    rig.watcher._read_evidence = good
    script_turn_end(rig, rig.now.timestamp() - START.timestamp() + 0.5)
    obs = rig.tick(1.0)
    assert (obs.verdict.state, obs.painted.state) == (STATE_UNKNOWN, STATE_UNKNOWN)


def test_a_held_question_is_not_re_raised_and_a_new_one_still_alerts(tmp_path, monkeypatch):
    from src.core.attention import watcher as watcher_module

    rig = Rig(tmp_path, hold=held_by_rig_clock)
    ask = AttentionVerdict(STATE_NEEDS_USER, REASON_PERMISSION, TIER_PANE)
    script = iter([ask, REFUSED, REFUSED, ask])
    monkeypatch.setattr(watcher_module, "resolve_attention", lambda _evidence: next(script))
    rig.records, rig.status, rig.status_since = [prompt(START), answer(START)], "busy", START
    seen = [rig.tick(1.0) for _ in range(4)]
    assert [o.painted.state for o in seen] == [STATE_NEEDS_USER] * 4
    assert [o.verdict.state for o in seen] == [STATE_NEEDS_USER, STATE_UNKNOWN, STATE_UNKNOWN, STATE_NEEDS_USER]
    assert len(rig.toasts) == 1


def test_the_deadline_wake_is_scheduled_so_gray_is_not_painted_a_pass_late(tmp_path):
    from src.core.attention.settle_wake import settle_delay

    rig = Rig(tmp_path, hold=held_by_rig_clock)
    start_busy(rig)
    script_turn_end(rig, 0.5)
    first = rig.tick(1.0)
    assert (first.light_until - first.evidence.now).total_seconds() == pytest.approx(HOLD_SECONDS)
    assert settle_delay(first) == pytest.approx(2.6)
    for at in (2.0, 3.0, 4.0, 5.0, 5.5):
        script_turn_end(rig, at - 0.5)
        late = rig.tick(at - (rig.now - START).total_seconds())
    assert late.painted.state == STATE_BUSY and (late.light_until - late.evidence.now).total_seconds() == pytest.approx(1.5)
    assert settle_delay(late) == pytest.approx(1.6)
    script_turn_end(rig, 6.6)
    assert rig.tick(1.5).painted.state == STATE_UNKNOWN
