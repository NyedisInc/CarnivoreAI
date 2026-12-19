
import asyncio
from types import SimpleNamespace
from datetime import timedelta

from src.core.event_hub import EventHub
from src.core.session_status import STATUS_IDLE, STATUS_UNKNOWN, STATUS_WORKING
from tests.python.attention.light_hold_rig import Rig, held_by_rig_clock
from tests.python.attention.test_light_hold_consumers import into_refusal
from tests.test_dead_pane_not_running import _register, _row, mgr  # noqa: F401


def test_the_manager_row_carries_the_held_light_beside_the_raw_status(mgr, tmp_path):  # noqa: F811
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    into_refusal(rig, "busy")
    _register(mgr, "ses_light", "cloude_light", tmp_path)
    mgr._attention_watcher = SimpleNamespace(observation_for=lambda sid, now=None: rig.watcher.observation_for(sid, rig.now),
                                             process_floor_for=lambda _sid: None)
    info = mgr._session_info_for("ses_light", status_map=_row("cloude_light", STATUS_IDLE))
    assert info is not None and info.activity_status == STATUS_UNKNOWN
    assert info.light is not None and info.light.activity_status == STATUS_WORKING


def test_a_browsers_only_publish_skips_the_paired_computer(tmp_path):
    hub = EventHub()
    browser, peer = hub.register(), hub.register(reduced=True, peer=True)
    delivered = hub.publish({"type": "t", "activity_status": "working"}, browsers_only=True)

    async def waiting(client):
        try:
            return await asyncio.wait_for(client.stream.get(), timeout=0.2)
        except asyncio.TimeoutError:
            return None

    assert delivered == 1
    assert '"working"' in asyncio.run(waiting(browser)) and asyncio.run(waiting(peer)) is None


def test_reads_failing_through_the_deadline_release_the_held_light_without_a_stale_prompt_flag(tmp_path):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    held = into_refusal(rig, "busy")
    assert held.new_user_prompt_at is not None and held.transcript_appended
    rig.watcher._read_evidence = lambda _t, _n: None
    for _ in range(2):
        rig.now += timedelta(seconds=3.0)
        asyncio.run(rig.watcher.tick_once())
    published = rig.observations[-1]
    assert published.light_verdict is None and not published.stale
    assert published.new_user_prompt_at is None and published.transcript_appended is False
