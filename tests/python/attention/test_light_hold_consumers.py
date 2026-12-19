
import asyncio
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, List, Tuple
from unittest.mock import MagicMock

import pytest

from src.core.attention import light_paint
from src.core import session_change_notice
from src.core.attention import watcher as watcher_module
from src.core.attention import wiring_builders as builders
from src.core.attention.display import to_display
from src.core.attention.evidence import (
    REASON_PERMISSION, STATE_BUSY, STATE_DONE_IDLE, STATE_NEEDS_USER, STATE_UNKNOWN, TIER_PANE, AttentionVerdict,
)
from src.core.event_hub import EventHub
from src.core.session_output import waits
from src.core.session_status import STATUS_IDLE, STATUS_UNKNOWN, STATUS_WORKING
from src.models import Session, SessionInfo
from tests.python.attention.light_hold_rig import START, Rig, answer, held_by_rig_clock, prompt, turn_end
from tests.test_attention_wiring import no_real_pulls  # noqa: F401

PASS = 2.0
LIGHTS = ["busy", "done_idle"]


def at_rest(rig: Rig, seconds_ago: float = 60.0) -> None:
    end = rig.now - timedelta(seconds=seconds_ago)
    rig.records = [prompt(end - timedelta(seconds=30)), answer(end - timedelta(seconds=1)), turn_end(end)]
    rig.status, rig.status_since = "idle", end
    assert rig.tick(0).verdict.state == STATE_DONE_IDLE


def working(rig: Rig) -> None:
    rig.records = [prompt(rig.now - timedelta(seconds=30)), answer(rig.now - timedelta(seconds=1))]
    rig.status, rig.status_since = "busy", rig.now - timedelta(seconds=30)
    assert rig.tick(0).verdict.state == STATE_BUSY


def into_refusal(rig: Rig, light: str):
    if light == "busy":
        working(rig)
    else:
        at_rest(rig)
    end = rig.now + timedelta(seconds=1.2)
    rig.records += [prompt(rig.now + timedelta(seconds=0.1)), answer(end - timedelta(seconds=0.1)), turn_end(end)]
    rig.status, rig.status_since = "idle", end
    obs = rig.tick(PASS)
    assert (obs.verdict.state, obs.painted.state) == (STATE_UNKNOWN, STATE_BUSY if light == "busy" else STATE_DONE_IDLE), obs.verdict
    return obs


def into_refusal_from_question(rig: Rig, monkeypatch: pytest.MonkeyPatch):
    ask = AttentionVerdict(STATE_NEEDS_USER, REASON_PERMISSION, TIER_PANE)
    rig.records, rig.status, rig.status_since = [prompt(START), answer(START)], "busy", START
    with monkeypatch.context() as patched:
        patched.setattr(watcher_module, "resolve_attention", lambda _e: ask)
        assert rig.tick(PASS).painted.state == STATE_NEEDS_USER
    end = rig.now + timedelta(seconds=PASS - 0.5)
    rig.records += [prompt(rig.now + timedelta(seconds=0.1)), answer(end - timedelta(seconds=0.1)), turn_end(end)]
    rig.status, rig.status_since = "idle", end
    obs = rig.tick(PASS)
    assert (obs.verdict.state, obs.painted.state) == (STATE_UNKNOWN, STATE_NEEDS_USER)
    return obs


def listing_status(observation: Any) -> str:
    return to_display(observation.verdict, unread=False, tmux_status=STATUS_UNKNOWN)


@pytest.mark.parametrize("light", LIGHTS)
def test_restart_gate_and_creator_delete_read_raw_not_the_held_light(tmp_path, light):
    from src.core.restart_live_gate import nothing_running
    import src.core.hosts.identity as identity

    rig = Rig(tmp_path, hold=held_by_rig_clock)
    obs = into_refusal(rig, light)
    info = SimpleNamespace(activity_status=listing_status(obs), activity_hint=None, background_open=0, subagents_running=0, timers_live=0)
    evidence = SimpleNamespace(agent_family="claude", timers=SimpleNamespace(state="ok", live=0), subagents=SimpleNamespace(state="ok", running=0),
                               background_process=SimpleNamespace(state="none", count=0), background_open=0, parked_work=None)

    async def get_info(_sid):
        return info

    async def fresh(_sid):
        return evidence

    manager = SimpleNamespace(_registry=SimpleNamespace(backends={"ses_light": SimpleNamespace(tmux_session="cloude_light")}),
                              get_session_info=get_info, _fresh_evidence=fresh)
    real, identity.is_remote_backend = identity.is_remote_backend, lambda _b: False
    try:
        assert asyncio.run(nothing_running(manager, "cloude_light")) is False
    finally:
        identity.is_remote_backend = real
    assert info.activity_status == STATUS_UNKNOWN


def hook_for(rig: Rig, *, frames: List[Tuple[dict, dict]], idle_clock: Any = None) -> Any:
    class RecordingHub(EventHub):

        client_count = 1

        def publish(self, frame, **kw):
            frames.append((frame, kw))
            return 1

    hub = RecordingHub()
    app_state = SimpleNamespace(event_hub=hub)
    effects = MagicMock()
    effects.instance_for.return_value = (None, None)
    hooks = builders.ObservationHooks(*(MagicMock() for _ in range(8)))
    manager = SimpleNamespace(_is_unread=lambda *a: False)
    hook = builders.make_on_observation(manager, app_state, effects, hooks, idle_clock)
    return lambda observation: hook(rig.target, observation)


@pytest.fixture
def quiet_parity(monkeypatch):
    seen: List[str] = []
    monkeypatch.setattr(builders.timeline_parity, "PARITY", SimpleNamespace(on_observation=lambda _sid, _ev, display: seen.append(display)))
    return seen


@pytest.mark.parametrize("light", LIGHTS)
def test_send_and_wait_sees_the_finish_edge_while_browsers_see_no_gray(tmp_path, monkeypatch, quiet_parity, light):
    registry = waits.WaitRegistry()
    monkeypatch.setattr(waits, "REGISTRY", registry)
    frames: List[Tuple[dict, dict]] = []
    listened: List[str] = []
    session_change_notice.add_frame_listener(lambda frame: listened.append(frame.get("activity_status")))
    try:
        rig = Rig(tmp_path, hold=held_by_rig_clock)
        hook = hook_for(rig, frames=frames)

        working(rig) if light == "busy" else at_rest(rig)
        hook(rig.observations[-1])

        async def scenario():
            waiter = asyncio.create_task(waits.run_wait(
                registry=registry, session_id="ses_light", caller="c", spec=waits.WaitSpec(("idle", "blocked"), None, 2.0, 0),
                initial_status=None, pipe=None, since=None, is_gone=lambda: False, decode=lambda b: "", clean=lambda s: s))
            await asyncio.sleep(0.05)
            end = rig.now + timedelta(seconds=1.2)
            rig.records += [prompt(rig.now + timedelta(seconds=0.1)), answer(end - timedelta(seconds=0.1)), turn_end(end)]
            rig.status, rig.status_since = "idle", end
            for _ in range(4):
                rig.now += timedelta(seconds=PASS)
                await rig.watcher.tick_once()
                hook(rig.observations[-1])
            return await waiter

        outcome = asyncio.run(scenario())
    finally:
        session_change_notice._FRAME_LISTENERS.clear()
    assert outcome.status == "matched" and outcome.state == STATUS_IDLE
    browser = [frame["activity_status"] for frame, _kw in frames]
    assert browser and STATUS_UNKNOWN not in browser, browser
    assert STATUS_UNKNOWN in listened


def test_the_status_frame_is_painted_for_browsers_and_raw_for_peers_and_listeners(tmp_path, quiet_parity):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    frames: List[Tuple[dict, dict]] = []
    heard: List[str] = []
    session_change_notice.add_frame_listener(lambda frame: heard.append(frame.get("activity_status")))
    try:
        hook = hook_for(rig, frames=frames)
        working(rig)
        hook(rig.observations[-1])
        into_refusal(rig, "busy")
        hook(rig.observations[-1])
    finally:
        session_change_notice._FRAME_LISTENERS.clear()
    assert [f["activity_status"] for f, _ in frames] == [STATUS_WORKING, STATUS_WORKING]
    painted, kwargs = frames[-1]
    assert kwargs["peer_frame"]["activity_status"] == STATUS_UNKNOWN
    assert heard == [STATUS_WORKING, STATUS_UNKNOWN]


def test_a_hold_that_runs_out_tells_browsers_alone(tmp_path, quiet_parity):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    frames: List[Tuple[dict, dict]] = []
    heard: List[str] = []
    session_change_notice.add_frame_listener(lambda frame: heard.append(frame.get("activity_status")))
    try:
        hook = hook_for(rig, frames=frames)
        into_refusal(rig, "busy")
        hook(rig.observations[-1])
        for _ in range(4):
            end = rig.now + timedelta(seconds=PASS - 0.5)
            rig.records = [prompt(end - timedelta(seconds=30)), answer(end - timedelta(seconds=1)), turn_end(end)]
            rig.status_since = end
            rig.tick(PASS)
            hook(rig.observations[-1])
    finally:
        session_change_notice._FRAME_LISTENERS.clear()
    browser = [f["activity_status"] for f, _ in frames]
    assert browser[-1] == STATUS_UNKNOWN and browser.count(STATUS_UNKNOWN) == 1
    assert heard.count(STATUS_UNKNOWN) == 1


@pytest.mark.parametrize("light", LIGHTS)
def test_the_state_audit_counts_the_held_stretch_as_the_light_and_a_longer_one_as_unknown(tmp_path, light):
    from src.core.state_audit.recorder import StateAudit
    from src.core.state_audit.store import StateAuditStore

    rig = Rig(tmp_path, hold=held_by_rig_clock)
    audit = StateAudit(StateAuditStore(tmp_path / "audit.db"), submit=lambda fn, *a: fn(*a), monotonic=lambda: 1.0, flush_seconds=60.0)
    audit.observe("ses_light", into_refusal(rig, light))
    assert audit.open_unknowns() == []
    for _ in range(4):
        end = rig.now + timedelta(seconds=PASS - 0.5)
        rig.records = [prompt(end - timedelta(seconds=30)), answer(end - timedelta(seconds=1)), turn_end(end)]
        rig.status_since = end
        audit.observe("ses_light", rig.tick(PASS))
    assert [row["reason"] for row in audit.open_unknowns()] == ["no_evidence"]


def test_the_esc_on_a_held_question_adds_no_phantom_card(tmp_path, monkeypatch):
    from src.core.approvals.inbox import DialogProvider

    rig = Rig(tmp_path, hold=held_by_rig_clock)
    ask = AttentionVerdict(STATE_NEEDS_USER, REASON_PERMISSION, TIER_PANE)
    rig.records, rig.status, rig.status_since = [prompt(START), answer(START)], "busy", START
    monkeypatch.setattr(watcher_module, "resolve_attention", lambda _e: ask)
    rig.tick(PASS)
    monkeypatch.undo()
    end = rig.now + timedelta(seconds=PASS - 0.5)
    rig.records.append(turn_end(end))
    rig.status, rig.status_since = "idle", end
    obs = rig.tick(PASS)
    assert (obs.verdict.state, obs.painted.state) == (STATE_UNKNOWN, STATE_NEEDS_USER)
    assert DialogProvider(lambda: rig.watcher, lambda: None)._open() == []


@pytest.mark.parametrize("light", LIGHTS + ["question"])
def test_the_prompt_ack_runs_on_the_reading_that_carries_the_new_prompt(tmp_path, monkeypatch, light):
    from src.core.attention.side_effects import AttentionSideEffects

    rig = Rig(tmp_path, hold=held_by_rig_clock)
    obs = into_refusal_from_question(rig, monkeypatch) if light == "question" else into_refusal(rig, light)
    assert obs.new_user_prompt_at is not None
    effects, acks = AttentionSideEffects.__new__(AttentionSideEffects), []

    class Quiet:
        def __getattr__(self, _name):
            return lambda *a, **k: None

    effects._auto_ack = lambda sid, kind, at: acks.append(kind)
    effects._remote = lambda _sid: False
    effects.instance_for = lambda _sid: ("cloude_light", 1)
    effects._guard = lambda _event, _sid, fn, *a: fn(*a) if fn is effects._auto_ack else None
    effects._usage_watch = effects._subagent_work = effects._manager = Quiet()
    for name in ("_infer_agent", "_persist_state", "_stamp_work", "_sync_title", "_bind_conversation"):
        setattr(effects, name, None)
    effects.on_observation(rig.target, obs)
    assert acks == ["UserPromptSubmit"]


def test_the_idle_clock_run_is_broken_by_the_raw_refusal_of_a_held_idle(tmp_path, quiet_parity):
    from src.core.auto_sleep.idle_clock import IdleClock

    clock = IdleClock()
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    hook = hook_for(rig, frames=[], idle_clock=clock)
    at_rest(rig, seconds_ago=3600.0)
    hook(rig.observations[-1])
    began = clock.run_for("ses_light").since
    for _ in range(5):
        rig.tick(PASS)
        hook(rig.observations[-1])
    assert clock.run_for("ses_light").since == began
    into_refusal_after_rest(rig)
    hook(rig.observations[-1])
    for _ in range(3):
        rig.tick(PASS)
        hook(rig.observations[-1])
    run = clock.run_for("ses_light")
    assert run is None or run.since > began, "the turn must end the idle run, held light or not"


def into_refusal_after_rest(rig: Rig) -> None:
    end = rig.now + timedelta(seconds=1.2)
    rig.records += [prompt(rig.now + timedelta(seconds=0.1)), answer(end - timedelta(seconds=0.1)), turn_end(end)]
    rig.status, rig.status_since = "idle", end
    obs = rig.tick(PASS)
    assert (obs.verdict.state, obs.painted.state) == (STATE_UNKNOWN, STATE_DONE_IDLE)


def test_the_parity_hook_is_given_the_raw_light_and_unchanged_evidence(tmp_path, quiet_parity):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    frames: List[Tuple[dict, dict]] = []
    hook = hook_for(rig, frames=frames)
    obs = into_refusal(rig, "busy")
    hook(obs)
    assert quiet_parity == [STATUS_UNKNOWN]
    from src.core.attention.resolve import resolve_attention
    assert resolve_attention(obs.evidence).rest_unconfirmed is True


def info_for(observation: Any) -> SessionInfo:
    from src.core.attention.display import activity_hint_for, status_source_for

    verdict = observation.verdict
    return SessionInfo(session=Session(id="ses_light", working_dir="/w"), unread=False,
                       activity_status=listing_status(observation), status_source=status_source_for(verdict),
                       activity_hint=verdict.activity_hint or activity_hint_for(observation.evidence.registry),
                       light=light_paint.light_of(observation, unread=False))


@pytest.mark.parametrize("light,expected", [("busy", STATUS_WORKING), ("done_idle", STATUS_IDLE)])
def test_the_listing_row_is_raw_to_the_server_and_painted_on_the_browser_wire(tmp_path, light, expected):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    info = info_for(into_refusal(rig, light))
    assert info.activity_status == STATUS_UNKNOWN and info.light.activity_status == expected
    sent = light_paint.for_browser([info])[0]
    assert sent.activity_status == expected and sent.light is None
    assert info.activity_status == STATUS_UNKNOWN
    assert "light" not in info.model_dump(mode="json")


@pytest.mark.parametrize("hint", ["background", "question:2/3"])
def test_a_held_light_swaps_its_hint_and_source_with_its_status(tmp_path, monkeypatch, hint):
    from src.core.attention.evidence import REASON_QUESTION, REASON_SUBAGENTS, TIER_TRANSCRIPT

    held = (AttentionVerdict(STATE_BUSY, REASON_SUBAGENTS, TIER_TRANSCRIPT, activity_hint=hint) if hint == "background"
            else AttentionVerdict(STATE_NEEDS_USER, REASON_QUESTION, TIER_TRANSCRIPT, activity_hint=hint))
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    rig.records, rig.status, rig.status_since = [prompt(START), answer(START)], "busy", START
    with monkeypatch.context() as patched:
        patched.setattr(watcher_module, "resolve_attention", lambda _e: held)
        before = rig.tick(PASS)
    end = rig.now + timedelta(seconds=PASS - 0.5)
    rig.records.append(turn_end(end))
    rig.status, rig.status_since = "idle", end
    during = rig.tick(PASS)
    assert during.verdict.state == STATE_UNKNOWN and during.painted.activity_hint == hint
    sent = light_paint.for_browser([info_for(during)])[0]
    unheld = light_paint.for_browser([info_for(before)])[0]
    assert (sent.activity_status, sent.activity_hint, sent.status_source) == (unheld.activity_status, unheld.activity_hint, unheld.status_source)
    assert sent.activity_hint == hint


def test_a_paired_computers_listing_and_an_unheld_row_stay_raw(tmp_path):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    working(rig)
    info = info_for(rig.observations[-1])
    assert info.light is None and light_paint.for_browser([info])[0] is info
    held = info_for(into_refusal(Rig(tmp_path / "second", hold=held_by_rig_clock) if (tmp_path / "second").mkdir() is None else rig, "busy"))
    assert light_paint.for_browser([held], is_peer=True)[0] is held


def test_the_row_and_its_light_come_from_one_observation_even_if_the_hold_ends_after_the_row_was_projected(tmp_path):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    held_obs = into_refusal(rig, "busy")
    row = info_for(held_obs)
    for _ in range(2):
        later = rig.tick(PASS)
    assert later.verdict.state == STATE_DONE_IDLE
    sent = light_paint.for_browser([row])[0]
    assert (row.activity_status, sent.activity_status) == (STATUS_UNKNOWN, STATUS_WORKING)
    assert not hasattr(light_paint, "mark_lights")


def test_the_state_read_of_a_pushed_row_is_raw(tmp_path):
    from src.core.listing_push import raw_lights
    from src.core.timeline import resolve

    rig = Rig(tmp_path, hold=held_by_rig_clock)
    info = info_for(into_refusal(rig, "busy"))
    raw_lights.remember([info])
    painted_row = light_paint.for_browser([info])[0].model_dump(mode="json")
    assert painted_row["activity_status"] == STATUS_WORKING
    ref = resolve._raw(resolve.LiveRef.from_row(painted_row))
    assert (ref.activity_status, ref.status_source) == (STATUS_UNKNOWN, info.status_source) and ref.lights()["status"] == STATUS_UNKNOWN
    manager_ref = resolve.LiveRef.from_info(info)
    assert manager_ref.lights()["status"] == STATUS_UNKNOWN


def test_the_light_stops_at_the_deadline_whatever_the_reads_do(tmp_path):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    into_refusal(rig, "busy")
    rig.watcher._read_evidence = lambda _t, _n: None
    seen = []
    for _ in range(4):
        rig.now += timedelta(seconds=3.0)
        asyncio.run(rig.watcher.tick_once())
        seen.append(rig.watcher.observation_for("ses_light", rig.now))
    assert [o.painted.state for o in seen[:2]] == [STATE_BUSY, STATE_UNKNOWN]
    assert not seen[1].stale


def test_a_hold_that_runs_out_sends_a_paired_computer_nothing(tmp_path, quiet_parity):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    frames: List[Tuple[dict, dict]] = []
    hook = hook_for(rig, frames=frames)
    hook(into_refusal(rig, "busy"))
    for _ in range(4):
        end = rig.now + timedelta(seconds=PASS - 0.5)
        rig.records = [prompt(end - timedelta(seconds=30)), answer(end - timedelta(seconds=1)), turn_end(end)]
        rig.status_since = end
        rig.tick(PASS)
        hook(rig.observations[-1])
    last_frame, kwargs = frames[-1]
    assert last_frame["activity_status"] == STATUS_UNKNOWN and kwargs["browsers_only"] is True


def test_the_deadline_wake_is_really_scheduled(tmp_path):
    rig = Rig(tmp_path, hold=held_by_rig_clock)
    asked: List[Tuple[str, float]] = []
    rig.watcher._wake.wake_later = lambda session_id, delay: asked.append((session_id, round(delay, 2)))
    into_refusal(rig, "busy")
    assert asked and asked[-1][0] == "ses_light" and asked[-1][1] > 0
    for at in (2.0, 3.0, 4.0, 5.0, 5.5):
        end = rig.now + timedelta(seconds=PASS - 0.5)
        rig.records = [prompt(end - timedelta(seconds=30)), answer(end - timedelta(seconds=1)), turn_end(end)]
        rig.status_since = end
        rig.tick(PASS)
    assert asked[-1][1] <= 2.6


def test_a_hub_peer_gets_the_peer_frame_and_a_browser_the_painted_one():
    from src.core.event_hub import EventHub

    hub = EventHub()
    browser, peer = hub.register(), hub.register(reduced=True, peer=True)
    hub.publish({"type": "t", "activity_status": "working"}, peer_frame={"type": "t", "activity_status": "unknown"})

    async def drain(client):
        return await client.stream.get()

    assert '"working"' in asyncio.run(drain(browser)) and '"unknown"' in asyncio.run(drain(peer))


def test_the_production_builder_wires_the_light_hold_beside_beasts_mask(no_real_pulls):
    from src.core.attention.light_hold import LightHold
    from src.core.attention_wiring import build_attention_watcher
    from tests.test_attention_wiring import RecordingManager

    watcher = build_attention_watcher(RecordingManager({}, {}), tick_seconds=0.0)
    assert isinstance(watcher._light_hold, LightHold)
    assert watcher._hold_verdict.__self__.__class__.__name__ == "BeastHold"
