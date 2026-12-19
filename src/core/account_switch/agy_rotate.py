
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import structlog

from src.config.provider_accounts import ProviderAccount
from src.core.account_switch import auto_switch, limit_rotate, store
from src.core.account_switch.decide import gating_windows, rank_candidates
from src.core.account_switch.rotate_state import RotationState
from src.core.agy import accounts as agy_accounts, ledger as agy_ledger, login_swap
from src.core.agy.identity import row_is_agy
from src.core.agy.state import quota_exhausted, read_state
from src.core.attention.agy_conversation import agy_pid_under
from src.core.hosts.identity import is_remote_info
from src.core.provider_ledger import accounts_store
from src.core.session_delivery import bring_up
from src.core.session_respawn import LIVE_RESTART_REASON_USAGE_LIMIT_ROTATION
from src.models.activity_status import RESTING
from src.models.provider_ledger import LedgerSnapshot

logger = structlog.get_logger()

PROVIDER = "antigravity"

MAX_RESTARTS_PER_PASS = 4

RECORD_BLOCK_SECONDS = 5 * 3600

_RUNNING = False
_STATE = RotationState()


class CaptureError(Exception):

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _state_dir() -> Path:
    from src.config import settings

    return Path(settings.get_state_dir())


def _config_path() -> Path:
    from src.config import settings

    return Path(settings.auth_config_file).expanduser()


def activate_account(config_path: Path, account_id: str, *, state_dir: Optional[Path] = None) -> None:
    login_swap.activate(
        account_id, state_dir=state_dir or _state_dir(),
        account_ids=lambda: [a.id for a in accounts_store.list_accounts(config_path) if a.provider == PROVIDER],
        read_pointer=lambda: store.read_switch(config_path).active_for(PROVIDER),
        move_pointer=lambda picked: store.set_active(config_path, PROVIDER, picked),
    )


def _refuse_another_login(account_id: str, existing: bool, expected_id: str, accounts: List[ProviderAccount]) -> None:
    if account_id != expected_id or existing:
        raise CaptureError("login_changed")
    others = [a.id for a in accounts if a.provider == PROVIDER and a.id != expected_id]
    live = agy_accounts.read_live() if others else None
    if live is not None and any(agy_accounts.read_copy(other) == live for other in others):
        raise CaptureError("login_changed")


def capture_account(
    config_path: Path, *, state_dir: Optional[Path] = None, expected_id: Optional[str] = None,
    report: Optional[Callable[[], Optional[Dict[str, Any]]]] = None, proof: Optional[Callable[[str], bool]] = None,
) -> Tuple[ProviderAccount, bool]:
    from src.core.agy.install import ensure_installed, owner_statusline
    from src.core.agy.profile import ensure_agy_profile

    ensure_installed(state_dir or _state_dir())
    ensure_agy_profile(config_path, state_dir or _state_dir())
    sd = state_dir or _state_dir()
    with agy_accounts.swap_lock(sd):
        state = report() if report else agy_ledger.newest_state(sd)
        if state is None:
            raise CaptureError("owner_statusline" if owner_statusline() else "no_identity")
        email = str(state["email"]).strip()
        account_id = agy_accounts.account_id_for_email(email)
        accounts = accounts_store.list_accounts(config_path)
        existing = next((a for a in accounts if a.id == account_id), None)
        if expected_id is not None:
            _refuse_another_login(account_id, existing is not None, expected_id, accounts)
        try:
            agy_accounts.snapshot(account_id, **({} if proof is None else {"proof": proof}))
        except agy_accounts.AgyAccountError as exc:
            if exc.code == "no_live_login":
                raise CaptureError("no_live_login") from None
            raise
        display_name = (email.split("@", 1)[0].strip() or email)[:80]
        account = existing or ProviderAccount(id=account_id, name=display_name, provider=PROVIDER)
        if existing is None:
            accounts_store.upsert_account(config_path, account)
        agy_ledger.save_account_snapshot(sd, account_id, state)
        store.set_active(config_path, PROVIDER, account_id)
        if report is not None:
            login_swap.mark_proven(sd)
    return account, existing is None


def live_agy_sessions(infos: List[Any], parents: Dict[int, int], commands: Dict[int, str], state_dir: Path) -> List[Tuple[Any, Optional[Dict[str, Any]]]]:
    out: List[Tuple[Any, Optional[Dict[str, Any]]]] = []
    for info in infos:
        if is_remote_info(info) or info.activity_status == "dead" or not info.tmux_session:
            continue
        if not row_is_agy({"agent_family": info.agent_family, "agent_type": info.agent_type}):
            continue
        pid = agy_pid_under(info.session.pty_pid, parents, commands)
        out.append((info, read_state(state_dir, pid)))
    return out


def pick_target(rows: List[Any], *, capped_id: str, threshold: float, now: datetime, has_copy: Optional[Callable[..., bool]] = None) -> Optional[str]:
    ask = has_copy or agy_accounts.has_copy

    def usable(account_id: str) -> bool:
        try:
            return ask(account_id)
        except agy_accounts.AgyAccountError:
            return False

    for row in rank_candidates(rows, provider=PROVIDER, active_account_id=capped_id, threshold_percent=threshold, now=now):
        if usable(row.id):
            return row.id
    for row in sorted(rows, key=lambda r: r.id):
        if (
            row.provider == PROVIDER
            and row.id != capped_id
            and row.credential_state == "ok"
            and not row.windows
            and (row.login_expires_at is None or row.login_expires_at > now)
            and usable(row.id)
        ):
            return row.id
    return None


_OWED_PREFIX = "agy_continue:"


async def _deliver_owed_one(rotation: Any, state: RotationState, key: str, owed: Optional[Dict[str, Any]], info: Optional[Any]) -> None:
    from src.core.sessions.guarded_paste import PasteRefused

    if owed is None or state.continue_sent(key):
        return

    def abandon(reason: str) -> None:
        logger.warning("agy_rotation_continue_abandoned", tmux_session=owed.get("tmux"), reason=reason)
        state.drop_owed(key)

    if info is None:
        if state.owed_expired(key):
            abandon("pane_gone")
        return
    if info.activity_status == "dead":
        abandon("pane_dead")
        return
    if info.session.tmux_created_epoch != owed.get("epoch"):
        abandon("different_pane")
        return
    if not await rotation.ready_to_continue(info):
        if state.owed_expired(key):
            abandon("not_ready")
        return
    try:
        await rotation.paste_continue(info, owed.get("uuid"))
    except PasteRefused as exc:
        logger.info("agy_rotation_continue_refused", tmux_session=info.tmux_session, code=exc.code)
        if exc.code in bring_up.GONE_CODES:
            abandon(exc.code)
        elif not exc.nothing_pasted:
            state.mark_continue_sent(key)
            abandon(exc.code)
        elif state.owed_expired(key):
            abandon(exc.code)
        return
    state.mark_continue_sent(key)


async def _restart_one(
    manager: Any,
    rotation: Any,
    info: Any,
    *,
    send_continue: bool = True,
    state: Optional[RotationState] = None,
    record_id: Optional[str] = None,
) -> bool:
    from src.core.launch_profiles import resume_refusal
    from src.core.launch_profiles.agent_resume import ResumePrefixNotApproved
    from src.core.launch_profiles.resolve import LaunchProfileNotFound
    from src.core.launch_profiles.secrets import SecretError
    from src.core.pack.identity.home import ProjectMovedAway
    from src.core.sessions.guarded_paste import PasteRefused
    from src.core.swarm.switch import BodyHeld

    from src.core.backup_health import offload_autorestore  # noqa: PLC0415

    async def respawn() -> Any:
        return await manager.respawn_session(
            info.tmux_session, live_restart_confirmed=True, require_agent_resume=True, persist_account=False,
            live_restart_reason=LIVE_RESTART_REASON_USAGE_LIMIT_ROTATION,
        )

    async def conversation_of(_first: Any) -> Optional[str]:
        return getattr(info, "claude_session_uuid", None)

    try:
        result, _auto = await offload_autorestore.respawn_restoring(respawn, conversation_of)
    except ResumePrefixNotApproved as exc:
        logger.info("agy_rotation_restart_refused", tmux_session=info.tmux_session, why=resume_refusal.notify(exc))
        return False
    except (LaunchProfileNotFound, SecretError, ProjectMovedAway, BodyHeld, ValueError) as exc:
        logger.info("agy_rotation_restart_refused", tmux_session=info.tmux_session, error=type(exc).__name__)
        return False
    if not (isinstance(result, dict) and result.get("ok") is True and result.get("kind") == "agent"):
        logger.warning("agy_rotation_restart_not_ok", tmux_session=info.tmux_session)
        return False
    if not send_continue:
        return True
    owed_key = f"{_OWED_PREFIX}{record_id}:{info.tmux_session}" if record_id else None
    landed = await manager.get_session_info(info.session.id) if hasattr(manager, "get_session_info") else None
    if state is not None and owed_key is not None and landed is not None:
        state.owe_continue(owed_key, {
            "tmux": info.tmux_session,
            "epoch": getattr(landed.session, "tmux_created_epoch", None),
            "uuid": await rotation.session_uuid(landed) if hasattr(rotation, "session_uuid") else None,
        })
    if await rotation.wait_ready(info.session.id):
        ready = await manager.get_session_info(info.session.id) if hasattr(manager, "get_session_info") else None
        if ready is not None:
            if state is not None and owed_key is not None:
                await _deliver_owed_one(rotation, state, owed_key, state.owed(owed_key), ready)
            else:
                try:
                    await rotation.paste_continue(ready, await rotation.session_uuid(ready))
                except PasteRefused as exc:
                    logger.info("agy_rotation_continue_refused", tmux_session=info.tmux_session, code=exc.code)
    return True


async def rotate(manager: Any, app_state: Any, snapshot: LedgerSnapshot, accounts: List[ProviderAccount], switch: Any, *,
                 config_path: Path, state_dir: Path, now: datetime, parents: Dict[int, int], commands: Dict[int, str]) -> List[str]:
    rotation = limit_rotate.Rotation(app_state, lambda: config_path)
    infos = await manager.list_session_infos()
    sessions = live_agy_sessions(infos, parents, commands, state_dir)
    local_agy = {info.tmux_session: info for info, _ in sessions}
    owed_agy = {k: v for k, v in _STATE.owed_records().items() if k.startswith(_OWED_PREFIX)}
    if owed_agy:
        await asyncio.gather(*(
            _deliver_owed_one(rotation, _STATE, key, owed, local_agy.get(owed.get("tmux")))
            for key, owed in owed_agy.items()
        ))

    capped_id = switch.active_for(PROVIDER)
    if capped_id is None or not any(a.id == capped_id and a.provider == PROVIDER for a in accounts):
        if any(quota_exhausted(state) for _, state in sessions):
            logger.info("agy_rotation_skip", gate="no_active_account")
        return []

    any_exhausted = any(quota_exhausted(state) for _, state in sessions)
    active_row = next((r for r in snapshot.accounts if r.provider == PROVIDER and r.id == capped_id), None)
    threshold_hit = (
        not any_exhausted
        and active_row is not None
        and any(w.used_pct >= switch.threshold_percent for w in gating_windows(active_row, now))
    )
    if not any_exhausted and not threshold_hit:
        return []

    if login_swap.running_pids(commands):
        logger.info("agy_rotation_skip", gate="agy_running")
        return []
    record = "agy:%s:%d" % (capped_id, int(now.timestamp() // RECORD_BLOCK_SECONDS))
    allowed, why = _STATE.may_restart(record)
    if not allowed:
        logger.info("agy_rotation_skip", gate=why or "attempt_limit")
        return []
    target = pick_target(snapshot.accounts, capped_id=capped_id, threshold=switch.threshold_percent, now=now)
    if target is None:
        logger.info("agy_rotation_skip", gate="no_target")
        return []
    _STATE.record_attempt(record)
    try:
        await asyncio.to_thread(activate_account, config_path, target, state_dir=state_dir)
    except (agy_accounts.AgyAccountError, FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("agy_rotation_swap_failed", target=target, error=type(exc).__name__)
        return []
    reason = "limit_rotated" if any_exhausted else "auto"
    auto_switch.record_switch(app_state, provider=PROVIDER, from_account_id=capped_id, to_account_id=target, reason=reason)
    todo = [
        (info, quota_exhausted(state))
        for info, state in sessions
        if quota_exhausted(state) or (info.activity_status in RESTING and info.activity_hint is None)
    ]
    semaphore = asyncio.Semaphore(MAX_RESTARTS_PER_PASS)

    async def one(info: Any, send_continue: bool) -> Optional[str]:
        async with semaphore:
            return info.tmux_session if await _restart_one(
                manager, rotation, info, send_continue=send_continue, state=_STATE, record_id=record,
            ) else None

    restarted = [name for name in await asyncio.gather(*(one(i, cont) for i, cont in todo)) if name]
    logger.info("agy_limit_rotated", from_account_id=capped_id, to_account_id=target, reason=reason, restarted=len(restarted), sessions=len(sessions))
    return restarted


async def after_pass(snapshot: LedgerSnapshot, app_state: Any = None) -> List[str]:
    global _RUNNING
    manager = getattr(app_state, "session_manager", None) if app_state is not None else None
    if manager is None or _RUNNING:
        return []
    path = _config_path()
    try:
        switch = await asyncio.to_thread(store.read_switch, path)
        if not switch.auto_switch or switch.active_for(PROVIDER) is None:
            return []
        accounts = await asyncio.to_thread(accounts_store.list_accounts, path)
    except (FileNotFoundError, ValueError, OSError) as exc:
        logger.warning("agy_rotation_config_unreadable", error=type(exc).__name__)
        return []
    if not any(a.provider == PROVIDER for a in accounts):
        return []
    from src.core.claude_resume_argv import list_process_table

    rows = await asyncio.to_thread(list_process_table)
    if not rows:
        return []
    _RUNNING = True
    try:
        return await rotate(manager, app_state, snapshot, accounts, switch, config_path=path, state_dir=_state_dir(),
                            now=datetime.now(timezone.utc), parents={r.pid: r.ppid for r in rows}, commands={r.pid: r.command for r in rows})
    finally:
        _RUNNING = False
