
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

import pytest

from src.api.rotate_offer_listing import mark_rotate_offer
from src.core.attention.evidence import EvidenceIdentity
from src.core.session_rotate.conversation_size import ConversationSizeCache
from src.core.session_rotate.offer import ROTATE_OFFER_BYTES, rotate_offered
from src.core.session_rotate.offer_notice import (
    MEMO_MAX_AGE_SECONDS, PRUNE_INTERVAL_SECONDS, SEED_WINDOW_SECONDS, STATE_SLOT_PREFIX, make_offer_notice_raiser)
from src.core.notifications.sources import common
from src.models import Session, SessionInfo, Toast

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
MB = 1000 * 1000


def test_the_line_is_five_hundred_megabytes_decimal():
    assert ROTATE_OFFER_BYTES == 500 * MB


def test_the_size_is_one_stat_per_file_per_ttl_and_a_missing_file_is_not_measured(tmp_path: Path):
    path = tmp_path / "c.jsonl"
    path.write_bytes(b"x" * 10)
    now = [0.0]
    cache = ConversationSizeCache(clock=lambda: now[0], ttl=30.0)
    assert cache.size(path) == 10
    path.write_bytes(b"x" * 20)
    assert cache.size(path) == 10
    now[0] = 31.0
    assert cache.size(path) == 20
    assert cache.size(tmp_path / "missing.jsonl") is None and cache.size(None) is None


@pytest.mark.parametrize("size, expected", [
    (ROTATE_OFFER_BYTES + 1, True), (612 * MB, True), (ROTATE_OFFER_BYTES, False), (1, False), (None, False)])
def test_the_flag_crosses_at_the_line_and_a_null_size_gives_none(size: Optional[int], expected: bool):
    assert rotate_offered(family="claude", live=True, remote=False, size=size) is expected


@pytest.mark.parametrize("over", [{"family": "codex"}, {"live": False}, {"remote": True}])
def test_codex_dead_and_remote_rows_are_never_offered(over: dict):
    args = {"family": "claude", "live": True, "remote": False, "size": 900 * MB, **over}
    assert rotate_offered(**args) is False


def _row(family: str = "claude", status: str = "idle", host: str = "local") -> SessionInfo:
    return SessionInfo(session=Session(id="ses_1", working_dir="/tmp/x"), agent_family=family, activity_status=status, host_key=host)


def _watcher(size: Optional[int], family: str = "claude") -> Any:
    observation = SimpleNamespace(stale=False, evidence=SimpleNamespace(conversation_bytes=size, agent_family=family))
    return SimpleNamespace(observation_for=lambda _id, now=None: observation)


def _mark(row: SessionInfo, watcher: Any) -> SessionInfo:
    mark_rotate_offer(SimpleNamespace(_attention_watcher=watcher), [row])
    return row


def test_the_listing_wrapper_carries_the_size_and_the_flag():
    big = _mark(_row(), _watcher(612 * MB))
    assert (big.conversation_bytes, big.rotate_offer) == (612 * MB, True)
    small = _mark(_row(), _watcher(10 * MB))
    assert (small.conversation_bytes, small.rotate_offer) == (None, False)


def test_a_size_change_below_the_line_changes_nothing_on_the_wire():
    first, later = _mark(_row(), _watcher(10 * MB)), _mark(_row(), _watcher(20 * MB))
    wire = {"exclude": {"session"}}
    assert first.model_dump(**wire) == later.model_dump(**wire)
    assert _mark(_row(), _watcher(612 * MB)).model_dump(**wire) != first.model_dump(**wire)


def test_an_unmeasured_row_carries_null_and_no_flag():
    row = _mark(_row(), _watcher(None))
    assert (row.conversation_bytes, row.rotate_offer) == (None, False)
    row = _mark(_row(), None)
    assert (row.conversation_bytes, row.rotate_offer) == (None, False)


def test_a_codex_dead_or_remote_row_carries_no_flag():
    assert _mark(_row("codex"), _watcher(900 * MB, "codex")).rotate_offer is False
    assert _mark(_row(status="dead"), _watcher(900 * MB)).rotate_offer is False
    assert _mark(_row(host="peer-1"), _watcher(900 * MB)).rotate_offer is False


class _Policy:
    def __init__(self, suppresses: bool) -> None:
        self.suppresses = suppresses


class _Manager:
    def __init__(self, muted: bool = False) -> None:
        self._notification_policy_store = object()
        self.muted = muted
        self.toasts: List[dict] = []

    def notification_policy_stamp(self, session_id: str) -> _Policy:
        return _Policy(self.muted)

    def record_toast(self, **kw: Any) -> Toast:
        self.toasts.append(kw)
        return Toast(id=f"t{len(self.toasts)}", session_id=kw["session_id"], kind=kw["kind"], title=kw["title"],
                     body=kw["body"], created_at=datetime.now(timezone.utc))


def _obs(size: Optional[int], conversation: Optional[str] = "conv-1", family: str = "claude", stale: bool = False) -> Any:
    evidence = SimpleNamespace(conversation_bytes=size, agent_family=family,
                               identity=EvidenceIdentity("carnivore", "t", 1, 1, conversation))
    return SimpleNamespace(stale=stale, evidence=evidence)


@pytest.fixture
def state(tmp_path: Path) -> Path:
    return tmp_path


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _raiser(manager: _Manager, state_dir: Path, sent: Optional[list] = None, clock: Optional[_Clock] = None, settled: bool = True):
    clock = clock or _Clock()
    raiser = make_offer_notice_raiser(manager, None, lambda sid, payload: (sent if sent is not None else []).append(sid),
                                      state_dir=state_dir, clock=clock)
    if settled:
        clock.now += SEED_WINDOW_SECONDS + 1
    return raiser


def test_one_notification_per_conversation_id_across_passes(state: Path):
    manager, sent = _Manager(), []
    raiser = _raiser(manager, state, sent)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, _obs(100 * MB))
    raiser(target, _obs(501 * MB))
    raiser(target, _obs(520 * MB))
    raiser(target, _obs(None))
    raiser(target, _obs(530 * MB))
    assert len(manager.toasts) == 1 and sent == ["ses_1"]
    assert (manager.toasts[0]["notify_type"], manager.toasts[0]["kind"]) == ("session.rotate_offer", "Notification")
    raiser(target, _obs(10 * MB, conversation="conv-2"))
    raiser(target, _obs(502 * MB, conversation="conv-2"))
    assert len(manager.toasts) == 2


def test_a_restart_does_not_repeat_the_notification(state: Path):
    first, second = _Manager(), _Manager()
    target = SimpleNamespace(session_id="ses_1")
    _raiser(first, state)(target, _obs(600 * MB))
    _raiser(second, state)(target, _obs(600 * MB))
    assert len(first.toasts) == 1 and second.toasts == []


def test_codex_stale_and_unbound_observations_are_not_told(state: Path):
    manager = _Manager()
    raiser = _raiser(manager, state)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, _obs(900 * MB, family="codex"))
    raiser(target, _obs(900 * MB, stale=True))
    raiser(target, _obs(900 * MB, conversation=None))
    assert manager.toasts == []


def test_a_muted_session_is_not_told_and_unmuting_does_not_replay(state: Path):
    manager = _Manager(muted=True)
    raiser = _raiser(manager, state)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, _obs(600 * MB))
    manager.muted = False
    raiser(target, _obs(600 * MB))
    assert manager.toasts == []


def test_an_unreadable_policy_does_not_settle_the_crossing_so_the_next_pass_tells_it(state: Path):
    manager = _Manager()
    manager.notification_policy_stamp = lambda _sid: None
    raiser = _raiser(manager, state)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, _obs(600 * MB))
    assert manager.toasts == [] and common.read_state(STATE_SLOT_PREFIX + "conv-1", state) is None
    manager.notification_policy_stamp = lambda _sid: _Policy(False)
    raiser(target, _obs(600 * MB))
    assert len(manager.toasts) == 1


def test_first_boot_seeds_conversations_already_over_the_line_silently(state: Path):
    manager, clock = _Manager(), _Clock()
    raiser = _raiser(manager, state, clock=clock, settled=False)
    target = SimpleNamespace(session_id="ses_1")
    for n in range(3):
        raiser(target, _obs(700 * MB, conversation=f"old-{n}"))
    assert manager.toasts == []
    clock.now += SEED_WINDOW_SECONDS + 1
    raiser(target, _obs(701 * MB, conversation="old-0"))
    raiser(target, _obs(600 * MB, conversation="new-crossing"))
    assert len(manager.toasts) == 1
    again = _raiser(_Manager(), state, clock=clock, settled=False)
    assert again is not None and float(common.read_state("session.rotate_offer.first_boot", state)) < clock.now - SEED_WINDOW_SECONDS


def test_old_memos_of_conversations_not_seen_are_pruned_after_thirty_days(state: Path):
    manager, clock = _Manager(), _Clock()
    common.write_state(STATE_SLOT_PREFIX + "gone", str(int(clock.now - MEMO_MAX_AGE_SECONDS - 1)), state)
    raiser = _raiser(manager, state, clock=clock)
    target = SimpleNamespace(session_id="ses_1")
    raiser(target, _obs(600 * MB, conversation="live"))
    clock.now += MEMO_MAX_AGE_SECONDS + PRUNE_INTERVAL_SECONDS
    raiser(target, _obs(600 * MB, conversation="live"))
    assert common.read_state(STATE_SLOT_PREFIX + "gone", state) is None
    assert common.read_state(STATE_SLOT_PREFIX + "live", state) is not None
    raiser(target, _obs(600 * MB, conversation="live"))
    assert len(manager.toasts) == 1
