
from __future__ import annotations

import dataclasses
import functools
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import structlog

from src.core.codex_helpers import alerts, install_kind, repair, repair_policy, stuck_prune
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.check import HelperCheck, Identity, identity_of, run_check
from src.core.codex_helpers.repair_state import RepairState

logger = structlog.get_logger(__name__)

Finder = Callable[[], Optional[str]]
Versioner = Callable[[str], Optional[str]]
Checker = Callable[[Identity, Optional[str]], HelperCheck]

Repairer = Callable[[str], repair.RepairResult]

_state_lock = threading.Lock()
_run_lock = threading.Lock()
_finder: Optional[Finder] = None
_versioner: Optional[Versioner] = None
_checker: Checker = run_check
_repairer: Optional[Repairer] = None
_state: RepairState = RepairState(None)
_on_change: Optional[Callable[[], None]] = None
_clock: Callable[[], float] = time.time
_checks: Dict[tuple, HelperCheck] = {}
_approval_said: Dict[Identity, list] = {}
_verdict_said: Dict[tuple, Tuple[str, Optional[str]]] = {}
_current: Optional[tuple] = None
_repairing = threading.Event()
_housekeeping: Optional[Callable[[], object]] = None
_recover_lock = threading.Lock()


def install(finder: Finder, versioner: Versioner, *, checker: Checker = run_check,
            repairer: Optional[Repairer] = None, on_change: Optional[Callable[[], None]] = None,
            state_path: Optional[Path] = None, clock: Callable[[], float] = time.time,
            housekeeping: Optional[Callable[[], object]] = None) -> None:
    global _finder, _versioner, _checker, _repairer, _on_change, _state, _clock, _housekeeping
    state = RepairState(state_path, clock)
    repair.recover_journal(state)
    with _state_lock:
        _state = state
        _finder, _versioner, _checker, _on_change, _clock = finder, versioner, checker, on_change, clock
        _housekeeping = housekeeping
        _repairer = repairer or functools.partial(_repair_by_kind, journal=state)


def _repair_by_kind(binary: str, *, journal: RepairState) -> repair.RepairResult:
    kind = install_kind.describe(binary).kind
    if kind == K.KIND_NPM:
        from src.core.codex_helpers import update  # noqa: PLC0415

        return update.reinstall_same_version(binary, journal)
    return repair.repair_install(binary, journal=journal)


def _ckey(identity: Identity, version: Optional[str]) -> tuple:
    return (identity, version)


def journal() -> RepairState:
    return _state


def uninstall() -> None:
    global _finder, _versioner, _checker, _repairer, _on_change, _current, _state, _housekeeping
    with _state_lock:
        _finder, _versioner, _checker, _repairer, _on_change, _current = None, None, run_check, None, None, None
        _state = RepairState(None)
        _checks.clear()
        _approval_said.clear()
        _verdict_said.clear()
        _housekeeping = None


def installed() -> bool:
    return _finder is not None


def installed_binary() -> Optional[str]:
    finder = _finder
    return finder() if finder is not None else None


def latest() -> Optional[HelperCheck]:
    with _state_lock:
        return _checks.get(_current) if _current is not None else None


def for_version(version: Optional[str]) -> Optional[HelperCheck]:
    if not version:
        return None
    with _state_lock:
        found = [c for c in _checks.values() if c.version == version]
    return max(found, key=lambda c: c.checked_at) if found else None


def _resolve_identity() -> Optional[tuple]:
    finder, versioner = _finder, _versioner
    if finder is None or versioner is None:
        return None
    binary = finder()
    identity = identity_of(binary) if binary else None
    if identity is None:
        return None
    return identity, versioner(identity[0]) or install_kind.package_version(install_kind.describe(identity[0]))


def _store(check: HelperCheck) -> Optional[HelperCheck]:
    global _current
    with _state_lock:
        before = _checks.get(_ckey(check.identity, check.version))
        _checks[_ckey(check.identity, check.version)] = check
        _current = _ckey(check.identity, check.version)
    return before


def _wake_listing() -> None:
    callback = _on_change
    if callback is None:
        return
    try:
        callback()
    except RuntimeError as exc:
        logger.warning("codex_helpers_notice_failed", error=str(exc))


def _announce(before: Optional[HelperCheck], check: HelperCheck, *, launch: bool = False) -> None:
    key = _ckey(check.identity, check.version)
    if before is None or before.verdict != check.verdict:
        logger.info("codex_helpers_verdict", version=check.version_label, verdict=check.verdict,
                    before=before.verdict if before else None, launch=launch)
        _wake_listing()
    if not check.failing:
        _resolve_disproved(check, launch=launch)
        return
    failed_step = check.repair.step if check.repair is not None and check.repair.outcome == K.REPAIR_FAILED else None
    verdict, step = _verdict_said.get(key, (None, None))
    if (verdict != check.verdict or failed_step not in (None, step)) and not (launch and check.verdict == K.HOST_FAILED):
        _verdict_said[key] = (check.verdict, failed_step)
        alerts.raise_for(check)


def _resolve_disproved(check: HelperCheck, *, launch: bool = False) -> None:
    healthy = check.verdict == K.OK
    for key in [known for known in _verdict_said if healthy or known[1] != check.version]:
        _verdict_said.pop(key, None)
    for identity in [known for known in _approval_said if known != check.identity]:
        _approval_said.pop(identity, None)
    alerts.resolve_for(check)
    if healthy and not launch and _state.pending_npm() is None:
        from src.core.codex_helpers import update  # noqa: PLC0415

        update.close_npm_alert_if_sound(check.identity[0])


def forget_checks() -> None:
    with _state_lock:
        _checks.clear()


def _state_key(identity: Identity, label: str) -> Optional[str]:
    info = install_kind.describe(identity[0])
    return f"{info.cache_key}|{label}" if info.kind in (K.KIND_CASK, K.KIND_NPM) else None


def _ident(identity: Identity) -> list:
    return list(identity_of(identity[0]) or identity)


def _under_watch(identity: Identity, cached: HelperCheck) -> bool:
    _state.reload()
    key = _state_key(identity, cached.version_label)
    return key is not None and repair_policy.recently_repaired(_state.attempts(key), _clock())


def _announce_approval(check: HelperCheck) -> None:
    if any(not h.readable for h in check.helpers):
        return
    said, now = _approval_said.get(check.identity, []), check.approval_pending
    if now and now != said:
        _approval_said[check.identity] = now
        alerts.raise_approval(check)
    elif said and not now and check.verdict != K.NOT_APPLICABLE:
        _approval_said.pop(check.identity, None)
        alerts.resolve_approval(check)


def _maybe_repair(identity: Identity, version: Optional[str], check: HelperCheck) -> HelperCheck:
    if check.verdict != K.HOST_FAILED or _repairer is None:
        return check
    key = _state_key(identity, check.version_label)
    if key is None:
        return dataclasses.replace(check, repair=repair.RepairResult(K.REPAIR_NOT_CASK))
    _state.reload()
    decision = repair_policy.decide(_state.attempts(key), _clock(), _ident(identity))
    stored = _state.result(key)
    if not decision.allowed and stored is not None:
        logger.info("codex_repair_not_repeated", version=check.version_label, reason=decision.reason,
                    did_not_hold=decision.did_not_hold)
        held = dataclasses.replace(repair.RepairResult.from_dict(stored), did_not_hold=decision.did_not_hold,
                                   gave_up=decision.reason == repair_policy.REASON_GAVE_UP)
        return dataclasses.replace(check, repair=held)
    _repairing.set()
    try:
        return _repair_and_recheck(identity, version, check, key, decision.did_not_hold)
    finally:
        _repairing.clear()


def _repair_and_recheck(identity: Identity, version: Optional[str], check: HelperCheck, key: str, did_not_hold: bool) -> HelperCheck:
    assert _repairer is not None
    result = _repairer(identity[0])
    if result.outcome == K.REPAIR_SKIPPED:
        return dataclasses.replace(check, repair=result)
    result = dataclasses.replace(result, did_not_hold=did_not_hold)
    if result.outcome != K.REPAIR_REPAIRED:
        _state.record(key, result.to_dict(), _ident(identity))
        return dataclasses.replace(check, repair=result)
    again = _checker(identity_of(identity[0]) or identity, version)
    if not again.failing:
        _state.end_swap()
        _state.record(key, result.to_dict(), _ident(identity))
        return dataclasses.replace(again, repair=result)
    restored = repair.restore(result, journal=_state) if result.kept_at else None
    logger.warning("codex_repair_recheck_failed", version=check.version_label, restored=restored)
    failed = dataclasses.replace(result, outcome=K.REPAIR_FAILED, step=K.STEP_RECHECK, restored=restored,
                                 detail="the host still did not answer after the swap")
    _state.record(key, failed.to_dict(), _ident(identity))
    return dataclasses.replace(check, repair=failed)


def _recover_pending_install() -> None:
    if _finder is None:
        return
    with _recover_lock:
        _state.refresh_npm()
        if _state.pending_npm() is None:
            return
        from src.core.codex_helpers import update  # noqa: PLC0415

        update.recover_npm_install(_state)
        if _state.pending_npm() is None:
            forget_checks()


def _tell_update_offer(version: Optional[str]) -> None:
    from src.core.codex_helpers import update  # noqa: PLC0415

    update.installed_seen(version)


def _run_housekeeping() -> None:
    global _housekeeping
    with _state_lock:
        work, _housekeeping = _housekeeping, None
    if work is not None:
        work()


def check_now(*, force: bool = False) -> Optional[HelperCheck]:
    _run_housekeeping()
    _recover_pending_install()
    resolved = _resolve_identity()
    if resolved is None:
        return None
    identity, version = resolved
    _tell_update_offer(version)
    with _run_lock:
        with _state_lock:
            cached = _checks.get(_ckey(identity, version))
        if (cached is not None and not force and not cached.failing and not cached.approval_pending
                and not _under_watch(identity, cached)):
            _store(cached)
            _resolve_disproved(cached)
            return cached
        with repair.repair_lock(install_kind.describe(identity[0]).lock_anchor) as held:
            if held:
                repair.clean_orphans(identity[0], journal=_state)
                stuck_prune.prune_stuck(identity[0], journal=_state)
            check = _checker(identity, version)
            if held:
                check = _maybe_repair(identity, version, check)
            repaired_now = check.repair is not None and check.repair.outcome == K.REPAIR_REPAIRED and not check.failing
            if check.repair is None and not check.failing and cached is not None and cached.repair is not None \
                    and cached.repair.outcome == K.REPAIR_REPAIRED:
                check = dataclasses.replace(check, repair=cached.repair)
        before = _store(check)
    _announce(before, check)
    _announce_approval(check)
    if repaired_now:
        alerts.raise_repaired(check)
    return check


def _wait_for_running_check() -> bool:
    deadline = time.monotonic() + K.LAUNCH_WAIT_SECONDS
    while not _repairing.is_set():
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        if _run_lock.acquire(timeout=min(left, K.LAUNCH_POLL_SECONDS)):
            return True
    return False


def before_launch() -> Optional[HelperCheck]:
    resolved = _resolve_identity()
    if resolved is None:
        return None
    key = _ckey(resolved[0], resolved[1])
    with _state_lock:
        cached = _checks.get(key)
    if cached is not None:
        return cached
    if not _wait_for_running_check():
        logger.warning("codex_helpers_launch_unchecked", repairing=_repairing.is_set())
        return None
    try:
        with _state_lock:
            cached = _checks.get(key)
        if cached is not None:
            return cached
        check = _checker(*resolved)
        before = _store(check)
    finally:
        _run_lock.release()
    _announce(before, check, launch=True)
    _announce_approval(check)
    return check


def status() -> dict:
    check = latest()
    body = {**check.to_dict(), "text": alerts.row_text(check)} if check else None
    return {"armed": installed(), "check": body}
