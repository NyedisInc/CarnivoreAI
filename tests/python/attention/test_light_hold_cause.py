
from datetime import timedelta

from src.core.attention.evidence import REASON_NO_EVIDENCE, REASON_TURN_ENDED, STATE_BUSY, STATE_DONE_IDLE, STATE_UNKNOWN, TIER_REGISTRY
from src.core.attention.resolve_rest import DONE_QUIET_SECONDS
from tests.python.attention.light_hold_rig import START, Rig, answer, prompt, turn_end


def finish_turn(rig: Rig, end) -> None:
    rig.records = [prompt(end - timedelta(seconds=30)), answer(end - timedelta(seconds=1)), turn_end(end)]
    rig.status, rig.status_since = "idle", end


def test_idle_registry_with_a_fresh_turn_end_reads_unknown_for_about_three_seconds(tmp_path):
    rig = Rig(tmp_path)
    rig.records = [prompt(START - timedelta(seconds=30)), answer(START - timedelta(seconds=1))]
    rig.status, rig.status_since = "busy", START - timedelta(seconds=30)
    assert rig.tick(0).verdict.state == STATE_BUSY
    end = START + timedelta(seconds=0.5)
    finish_turn(rig, end)
    seen = []
    for _ in range(6):
        obs = rig.tick(1.0)
        seen.append((obs.verdict.state, obs.verdict.reason, obs.verdict.tier))
    assert seen[0] == (STATE_UNKNOWN, REASON_NO_EVIDENCE, TIER_REGISTRY)
    assert seen[-1] == (STATE_DONE_IDLE, REASON_TURN_ENDED, TIER_REGISTRY)
    assert sum(1 for s in seen if s[0] == STATE_UNKNOWN) == DONE_QUIET_SECONDS
