
from __future__ import annotations

from pathlib import Path
from typing import List

from src.core.flow_data import live
from src.core.timeline import subscribe
from src.core.timeline.subscribe import PosRef, TimelineBatch
from src.plugins.sdk import transcript_events
from tests.python.timeline.exposure_helpers import CONV, SESSION, append, step, turn

TMUX, APP = "carnivore_t6", "ses_t6t6t6t6"


def _main(tmp_path: Path) -> Path:
    return tmp_path / "proj" / f"{CONV}.jsonl"


def _leased(keys: List[str]):
    named: List[str] = []
    watch = live.FeedWatch()
    watch.take(lambda: named.append(live.TOPIC), keys)
    return watch, named


def _batch(from_pos: PosRef, to_pos: PosRef, *, reset: str | None = None) -> TimelineBatch:
    return TimelineBatch(SESSION, CONV, "main", from_pos, to_pos, (), False, {}, reset)


def test_golden_flow_names_its_topic_once_per_append_from_the_hook_alone(tmp_path: Path, switch) -> None:
    transcript_events.reset()
    watch, named = _leased([APP, TMUX, SESSION])
    main = _main(tmp_path)
    append(main, turn(0, "a"))
    step(main)
    append(main, turn(10, "b"))
    step(main)
    step(main)
    append(main, turn(20, "c"))
    step(main)
    assert named == [live.TOPIC] * 3
    watch.stop()
    assert not transcript_events.listening() and not subscribe.listening()


def test_golden_another_session_and_an_unleased_run_name_nothing(tmp_path: Path, switch) -> None:
    transcript_events.reset()
    watch, named = _leased(["ses_somebodyelse", "carnivore_99", "another-session-uuid"])
    append(_main(tmp_path), turn(0, "a"))
    step(_main(tmp_path))
    assert named == []
    watch.stop()


def test_golden_a_file_cut_short_is_a_reset_that_moved_nothing_and_flow_re_reads(tmp_path: Path, switch) -> None:
    transcript_events.reset()
    watch, named = _leased([SESSION])
    main = _main(tmp_path)
    append(main, turn(0, "a") + turn(10, "b"))
    step(main)
    append(main, turn(20, "c"))
    step(main)
    assert len(named) == 2
    got: List[TimelineBatch] = []
    stop = subscribe.subscribe(None, got.append)
    main.write_bytes(b'{"type":"us')
    step(main)
    stop()
    assert got and got[-1].reset == "truncated" and got[-1].to_pos == got[-1].from_pos
    assert len(named) == 3
    watch.stop()


def test_a_gap_batch_that_moved_nothing_is_re_read(switch) -> None:
    transcript_events.reset()
    watch, named = _leased([SESSION])
    subscribe.publish(_batch(PosRef(0, None), PosRef(100, "s1")))
    assert len(named) == 1
    subscribe.publish(_batch(PosRef(100, "s1"), PosRef(100, "s1")))
    assert len(named) == 1
    subscribe.publish(_batch(PosRef(250, "s9"), PosRef(250, "s9")))
    assert len(named) == 2
    watch.stop()


def test_agent_files_and_main_file_keep_their_own_positions(switch) -> None:
    transcript_events.reset()
    watch, named = _leased([SESSION])
    subscribe.publish(_batch(PosRef(0, None), PosRef(10, "m1")))
    agent = TimelineBatch(SESSION, CONV, "a1", PosRef(0, None), PosRef(5, "x1"), (), False, {}, None)
    subscribe.publish(agent)
    subscribe.publish(TimelineBatch(SESSION, CONV, "a1", PosRef(5, "x1"), PosRef(9, "x2"), (), False, {}, None))
    subscribe.publish(_batch(PosRef(10, "m1"), PosRef(20, "m2")))
    assert len(named) == 4
    watch.stop()


def test_with_session_chat_off_the_watchers_signal_still_names_the_topic(tmp_path: Path, switch) -> None:
    transcript_events.reset()
    switch.on = False
    watch, named = _leased([TMUX])
    main = _main(tmp_path)
    append(main, turn(0, "a"))
    step(main)
    assert named == []
    transcript_events.publish_watcher_append("ses_unknown", TMUX)
    assert named == [live.TOPIC]
    watch.stop()


def test_with_session_chat_on_the_watchers_signal_is_silent_so_an_append_is_named_once(tmp_path: Path, switch) -> None:
    transcript_events.reset()
    watch, named = _leased([SESSION, TMUX])
    main = _main(tmp_path)
    append(main, turn(0, "a"))
    step(main)
    transcript_events.publish_watcher_append(APP, TMUX)
    assert named == [live.TOPIC]
    watch.stop()


def test_lease_keys_name_the_app_id_the_tmux_name_and_the_session_uuid() -> None:
    run = {"lanes": [{"app_id": APP, "tmux_name": TMUX, "session_uuid": SESSION}, {"app_id": None, "tmux_name": None, "session_uuid": None}]}
    assert live.lease_keys(run) == [APP, TMUX, SESSION]


def _on_observation(monkeypatch, family: str) -> None:
    from types import SimpleNamespace

    from src.core.attention import side_effects

    effects = object.__new__(side_effects.AttentionSideEffects)
    monkeypatch.setattr(effects, "_remote", lambda _sid: False, raising=False)
    monkeypatch.setattr(effects, "_guard", lambda *_a, **_k: None, raising=False)
    monkeypatch.setattr(effects, "instance_for", lambda _sid: (TMUX, 1), raising=False)
    observation = SimpleNamespace(transcript_appended=True, evidence=SimpleNamespace(agent_family=family, registry=SimpleNamespace(known=False)))
    try:
        effects.on_observation(SimpleNamespace(session_id=APP), observation)
    except (AttributeError, TypeError):
        pass


def test_on_observation_publishes_through_the_fallback_only(switch, monkeypatch) -> None:
    from src.core.attention import evidence as side_effects

    transcript_events.reset()
    watch, named = _leased([TMUX])
    _on_observation(monkeypatch, side_effects.FAMILY_CLAUDE)
    assert named == []
    _on_observation(monkeypatch, side_effects.FAMILY_CODEX)
    assert named == [live.TOPIC]
    switch.on = False
    from src.core.timeline import gate

    gate.reset_hook_gate()
    _on_observation(monkeypatch, side_effects.FAMILY_CLAUDE)
    assert named == [live.TOPIC] * 2
    watch.stop()


def test_the_switch_off_and_on_again_keeps_the_hook_subscription_and_forgets_positions(tmp_path: Path, switch) -> None:
    from src.core.timeline import gate

    transcript_events.reset()
    watch, named = _leased([SESSION])
    main = _main(tmp_path)
    append(main, turn(0, "a"))
    step(main)
    assert len(named) == 1
    switch.on = False
    gate.reset_hook_gate()
    gate.hook_on()
    switch.on = True
    gate.reset_hook_gate()
    gate.hook_on()
    switch.on = False
    gate.reset_hook_gate()
    gate.hook_on()
    switch.on = True
    gate.reset_hook_gate()
    append(main, turn(10, "b"))
    step(main)
    assert transcript_events.listening() and subscribe.listening()
    assert len(named) >= 2
    watch.stop()


def test_a_positions_only_flow_lease_makes_the_feeders_collect_no_event_bodies(tmp_path: Path, switch) -> None:
    transcript_events.reset()
    watch, _named = _leased([SESSION])
    assert subscribe.listening() and not subscribe.wants_events()
    got: List[TimelineBatch] = []
    stop = subscribe.subscribe(None, got.append)
    assert subscribe.wants_events()
    main = _main(tmp_path)
    append(main, turn(0, "a"))
    step(main)
    stop()
    assert got[-1].events
    watch.stop()
