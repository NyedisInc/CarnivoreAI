
from __future__ import annotations

import asyncio
from functools import partial
from typing import Any, Dict, Optional, Tuple

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from src.api import provider_account_removal_routes, provider_agy_routes, provider_ledger_routes, session_account_listing, session_crud_routes
from src.api.auth import require_auth
from src.config import settings
from src.core.account_switch import store
from src.core.agy import accounts as agy_accounts, auto_capture
from src.core.launch_profiles import codex_setup
from src.core.provider_ledger import accounts_store, login_kind, poller
from src.core.provider_setup import agy_login, agy_start, login_files, terminal_state
from src.core.provider_setup.attempts import BOOK, AddRefusal, Attempt, ProviderAttempts, new_attempt
from src.core.provider_setup.decide import Decision, decide
from src.core.provider_setup.gather import Reading, gather
from src.core.provider_setup.install_session import open_install_session
from src.core.provider_setup.installers import INSTALLERS
from src.core.provider_setup.reattach import reattach
from src.core.session_delivery.typed_watch import TYPED
from src.models.provider_ledger import ProviderAccountWrite, ProviderKind
from src.models.provider_setup import ProviderSetupAccount, ProviderSetupAdd, ProviderSetupFinish, ProviderSetupState
from src.models.session_requests import CreateSessionRequest

logger = structlog.get_logger(__name__)

_UNSURE = ("save_unsure", "save_unsure_again")
_REFUSALS: Dict[str, AddRefusal] = {"agy_login_changed": "changed", "agy_login_moved": "moved"}
_OPENS_NOTHING = ("accounts_unreadable", "owner_statusline", "processes_unreadable", "live_unreadable")
_LOOKS_AGAIN = (*_UNSURE, "no_live_login", "login_unheld", "login_moved_again")

router = APIRouter(prefix="/provider-ledger/setup", tags=["provider-ledger"], dependencies=[Depends(require_auth)])

_PRESS = asyncio.Lock()


async def _measure(request: Request, provider: str, account_id: Optional[str] = None) -> Tuple[Reading, Decision]:
    manager = request.app.state.session_manager

    def look() -> Reading:
        BOOK.load(settings.get_state_dir())
        attempts = BOOK.of(provider)
        reattach(manager, provider, attempts)
        known = (attempts.sign_in.found_id, attempts.sign_in.shown) if attempts.sign_in else None
        found = gather(
            provider, account_id=account_id, manager=manager, attempts=attempts,
            config_path=provider_ledger_routes._config_path(), state_dir=settings.get_state_dir(),
        )
        if attempts.sign_in and (attempts.sign_in.found_id, attempts.sign_in.shown) != known:
            BOOK.save()
        return found

    reading = await asyncio.to_thread(look)
    attempt = BOOK.of(provider).sign_in
    if provider == "antigravity" and attempt is not None and attempt.rearm and reading.session_id:
        attempt.rearm = False
        BOOK.of(provider).hold(None)
        _arm(request, attempt, BOOK.of(provider))
    return reading, decide(reading.facts)


async def _answer(provider: str, reading: Reading, decision: Decision) -> ProviderSetupState:
    installer, login = INSTALLERS[provider], reading.login
    return ProviderSetupState(
        provider=provider, installed=reading.facts.installed, signed_in=decision.signed_in, added=decision.added,
        next=decision.next, reason=decision.reason, install_command=await asyncio.to_thread(installer.command),
        install_page=installer.page, session_id=reading.session_id, account_id=reading.account_id,
        account_name=reading.account_name, other_name=reading.other_name,
        login_name=login.email if login and reading.facts.agy_login == "unlisted" else None, can_replace=reading.can_replace,
    )


async def _state(request: Request, provider: str, account_id: Optional[str] = None) -> ProviderSetupState:
    return await _answer(provider, *await _measure(request, provider, account_id))


async def _close(request: Request, attempt: Optional[Attempt]) -> None:
    manager = request.app.state.session_manager
    if attempt is None or not await asyncio.to_thread(terminal_state.is_live, manager, attempt.session_id):
        return
    try:
        await session_crud_routes.destroy_session(request, session_id=attempt.session_id)
    except HTTPException as exc:
        logger.warning("provider_setup_terminal_not_closed", session_id=attempt.session_id, status=exc.status_code)


async def _close_sign_in(request: Request, provider: str, attempt: Optional[Attempt], *, opening_again: bool = False) -> None:
    if provider == "antigravity" and attempt is not None:
        manager = request.app.state.session_manager
        unused = await asyncio.to_thread(agy_login.only_signing_in, manager, attempt, settings.get_state_dir())
        if not unused and opening_again:
            unused = await asyncio.to_thread(agy_login.nobody_typed, manager, attempt)
        if not unused:
            return
    await _close(request, attempt)


@router.get("/{provider}", response_model=ProviderSetupState)
async def get_provider_setup(
    provider: ProviderKind, request: Request, account_id: Optional[str] = Query(None, max_length=200)
) -> ProviderSetupState:
    """Where this provider stands: installed, signed in, added, the one next step and a closed reason code. Changes nothing.

    ``account_id`` names the claude or codex account being added; without it the one already signing in is described.
    ``unknown`` is a real answer: a check that could not be made is never reported as missing.
    Example: GET /provider-ledger/setup/codex -> {"installed": "no", "next": "install", "reason": "not_installed", ...}
    """
    return await _state(request, provider, account_id)


@router.post("/{provider}/install", response_model=ProviderSetupState)
async def install_provider_cli(provider: ProviderKind, request: Request) -> ProviderSetupState:
    """Open a visible terminal that runs the vendor's own install command, or return the one already running.

    Nothing is opened when the CLI is already there. An install terminal whose command ended without the CLI is closed first.
    Example: POST /provider-ledger/setup/claude/install -> {"next": "wait_install", "session_id": "ses_1a2b3c4d", ...}
    """
    async with _PRESS:
        state = await _state(request, provider)
        if state.next != "install":
            return state
        attempts = BOOK.of(provider)
        await _close(request, attempts.install)
        manager = request.app.state.session_manager
        session = await open_install_session(manager, request.app.state, provider)
        attempts.install = new_attempt(manager, session.id)
        await asyncio.to_thread(BOOK.save)
        if provider == codex_setup.CODEX_INSTALL_KIND:
            codex_setup.start_install_watcher(session.id, provider_ledger_routes._config_path(), manager)
        return await _state(request, provider)


@router.post("/{provider}/sign-in", response_model=ProviderSetupState)
async def sign_in_provider(provider: ProviderKind, body: ProviderSetupAccount, request: Request) -> ProviderSetupState:
    """Open the provider's own sign-in in a terminal, or return the one already open.

    Claude and codex sign in to the configured account ``account_id`` names (404 when it does not exist). An account that is signed
    in, or whose login has not been read yet, is only answered: a login is put over it with ``replace`` alone, and never where
    another account (or the tool itself) uses the same folder. Antigravity opens an agy session and arms the add that finishes by
    itself once a NEW login appears in that session; 409 ``agy_no_profile`` when no launch profile could be made. With its session
    already open on a listed account, the same call saves that account's login before the person switches away (``save_login``);
    ``replace`` then goes on without the save. A login that could not be tied to the account (``save_unsure``) is not saved, and the
    call opens a new session to read it afresh, closing the one before it only when nobody typed there. With the CLI missing, or a check that could not be made, nothing opens.
    Example: POST /provider-ledger/setup/codex/sign-in {"account_id": "work"} -> {"next": "wait_sign_in", "session_id": "ses_..."}
    """
    async with _PRESS:
        reading, decision = await _measure(request, provider, body.account_id)
        attempts = BOOK.of(provider)
        if reading.facts.installed != "yes" or decision.reason in _OPENS_NOTHING:
            return await _answer(provider, reading, decision)
        if decision.reason in ("save_login", "save_failed") or (decision.reason in _UNSURE and body.replace):
            await _keep_current_login(attempts, reading, skip=body.replace)
            return await _state(request, provider)
        if not _may_open(provider, reading, decision, replace=body.replace):
            return await _answer(provider, reading, decision)
        if provider == "antigravity" and not await _live_is_readable(attempts):
            return await _state(request, provider)
        before = attempts.sign_in if attempts.sign_in and attempts.sign_in.account_id == body.account_id else None
        await _close_sign_in(request, provider, attempts.sign_in, opening_again=True)
        await _close(request, attempts.install)
        attempts.drop_held()
        attempts.install, attempts.sign_in, attempts.add_refusal, attempts.added_id = None, None, None, None
        if provider == "antigravity":
            attempts.sign_in = await _open_agy(request, attempts)
            if before is not None:
                attempts.sign_in.misses = before.misses if before.unsure_id else 0
                attempts.sign_in.moved_id, attempts.sign_in.moves = before.moved_id, before.moves
        else:
            attempts.sign_in = await _open_login(request, body.account_id, again=body.replace)
            if body.replace and before is not None:
                attempts.sign_in.expected_identity = before.expected_identity
        await asyncio.to_thread(BOOK.save)
        return await _state(request, provider, body.account_id)


def _may_open(provider: str, reading: Reading, decision: Decision, *, replace: bool) -> bool:
    if decision.next == "sign_in" or decision.reason in _LOOKS_AGAIN:
        return True
    if decision.next == "wait_sign_in" or not replace:
        return False
    return provider == "antigravity" or reading.can_replace


async def _keep_current_login(attempts: ProviderAttempts, reading: Reading, *, skip: bool) -> None:
    attempt, login = attempts.sign_in, reading.login
    if attempt is None or login is None:
        return
    attempt.saved_id = attempt.unsaved_id = attempt.unsure_id = None
    try:
        if not skip and await asyncio.to_thread(agy_login.save_held, attempts, login.account_id, settings.get_state_dir()):
            await _mark_active(login.account_id)
        attempt.saved_id = login.account_id
        attempt.unsaved_id = login.account_id if skip else None
        attempts.hold(None)
    except agy_login.LoginNotSure:
        attempt.unsure_id = login.account_id
        attempt.misses += 1
        logger.warning("provider_setup_login_not_sure", account_id=login.account_id)
    except agy_accounts.AgyAccountError as exc:
        attempt.unsaved_id = login.account_id
        logger.warning("provider_setup_login_not_saved", code=exc.code)
    await asyncio.to_thread(BOOK.save)


async def _live_is_readable(attempts: ProviderAttempts) -> bool:
    try:
        await asyncio.to_thread(agy_accounts.read_live)
    except agy_accounts.AgyAccountError:
        attempts.live_refused = True
        return False
    return True


async def _mark_active(account_id: str) -> None:
    try:
        await asyncio.to_thread(store.set_active, provider_ledger_routes._config_path(), "antigravity", account_id)
    except (OSError, ValueError) as exc:
        logger.warning("provider_setup_active_not_noted", error=type(exc).__name__)
    settings.drop_auth_config_cache()
    session_account_listing.reset()


async def _open_login(request: Request, account_id: Optional[str], *, again: bool = False) -> Attempt:
    account = next((a for a in await provider_ledger_routes._stored_accounts() if a.id == account_id), None)
    had_login = account is not None and await asyncio.to_thread(login_files.login_file, account) == "yes"
    before = next((row.identity for row in poller.snapshot().accounts if row.id == account_id), None)
    try:
        session_id = (await provider_ledger_routes.start_provider_account_login(account_id or "", request)).session_id
    except HTTPException as exc:
        detail: Any = exc.detail if isinstance(exc.detail, dict) else {}
        if detail.get("code") != "login_in_progress":
            raise
        session_id = detail["session_id"]
    return new_attempt(
        request.app.state.session_manager, session_id, account_id=account_id, expected_identity=before, had_login=had_login,
        replaces=(before or "") if again else None,
    )


async def _open_agy(request: Request, attempts: ProviderAttempts) -> Attempt:
    config_path = provider_ledger_routes._config_path()
    known = frozenset(a.id for a in await asyncio.to_thread(accounts_store.list_accounts, config_path) if a.provider == "antigravity")
    profile_id = await asyncio.to_thread(agy_start.prepare, config_path, settings.get_state_dir())
    if profile_id is None:
        raise HTTPException(status_code=409, detail={"code": "agy_no_profile", "detail": "the antigravity launch profile could not be added"})
    try:
        live = await asyncio.to_thread(agy_accounts.read_live)
        held = live is not None
    except agy_accounts.AgyAccountError:
        live, held = None, True
    folder = await asyncio.to_thread(agy_start.sign_in_folder)
    session = await session_crud_routes.create_session(
        request, CreateSessionRequest(agent_type=profile_id, auto_start_claude=True, working_dir=str(folder)))
    await asyncio.to_thread(login_kind.stamp_login_session, request.app.state.session_manager, session.id)
    attempt = new_attempt(request.app.state.session_manager, session.id, known_ids=known, held_login=held)
    if attempt.tmux:
        TYPED.watch(attempt.tmux)
    attempts.hold(live)
    _arm(request, attempt, attempts)
    return attempt


def _arm(request: Request, attempt: Attempt, attempts: ProviderAttempts) -> None:
    manager, config_path, state_dir = request.app.state.session_manager, provider_ledger_routes._config_path(), settings.get_state_dir()

    def find() -> Optional[str]:
        login = agy_login.shown_in(manager, attempt, state_dir)
        listed = {a.id for a in accounts_store.list_accounts(config_path)}
        if login is None or not agy_login.arrived(attempt, login, listed):
            return None
        agy_login.see_arrived(manager, attempt, attempts, login.account_id, agy_accounts.read_live())
        return login.account_id

    report = partial(agy_login.state_in, manager, attempt, state_dir)
    auto_capture.arm(attempt.started_at, find=find, report=report, proof=partial(agy_login.is_arrived, manager, attempt, attempts), done=attempts.drop_held)


@router.post("/{provider}/add", response_model=ProviderSetupState)
async def add_signed_in_login(provider: ProviderKind, request: Request, body: Optional[ProviderSetupAdd] = None) -> ProviderSetupState:
    """Add the login this computer already holds (antigravity's, or codex's own), when it is not on the list yet.

    Exactly the login the state names is added: when antigravity turns out to hold another one by then, nothing is written and the
    answer is ``login_changed``. Only the panel's own terminal is believed about who is signed in to antigravity: what another session shows
    (``login_seen``) is never added, the sign-in opens a terminal first. A login that was there when that terminal opened is added only
    while it is still the very same one (``login_moved`` otherwise: open it again). When that happened twice in a row to the same login
    (``login_moved_again``) ``anyway`` adds the one there was at the second refusal, if it is still there. With no
    login found in the keychain (``no_live_login``), or none that could be read (``live_unreadable``), nothing is added. An account that is already listed is never touched.
    Example: POST /provider-ledger/setup/antigravity/add -> {"next": "done", "account_name": "alice", ...}
    """
    async with _PRESS:
        reading, decision = await _measure(request, provider)
        if decision.next != "add" and decision.reason != "unlisted_waiting":
            return await _answer(provider, reading, decision)
        attempts = BOOK.of(provider)
        try:
            anyway = body is not None and body.anyway and decision.reason == "login_moved_again"
            added_id = await (_add_agy(request, attempts, reading, anyway=anyway) if provider == "antigravity" else _add_codex())
            attempts.added_id, attempts.add_refusal = added_id, None
            attempts.drop_held()
        except HTTPException as exc:
            code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
            logger.warning("provider_setup_add_refused", provider=provider, code=code)
            attempts.add_refusal, added_id = _REFUSALS.get(str(code), "failed"), None
            if attempts.add_refusal == "moved" and attempts.sign_in is not None and reading.login is not None:
                attempts.sign_in.count_move(reading.login.account_id)
                if attempts.sign_in.moves >= 2:
                    await _see_again(attempts, reading.login.account_id)
                await asyncio.to_thread(BOOK.save)
        return await _state(request, provider, None if provider == "antigravity" else added_id)


async def _see_again(attempts: ProviderAttempts, account_id: str) -> None:
    try:
        attempts.see(account_id, await asyncio.to_thread(agy_accounts.read_live), again=True)
    except agy_accounts.AgyAccountError:
        attempts.live_refused = True


async def _add_agy(request: Request, attempts: ProviderAttempts, reading: Reading, *, anyway: bool = False) -> str:
    if attempts.sign_in is None or reading.login is None:
        raise HTTPException(status_code=409, detail={"code": "agy_no_identity", "detail": "no login was seen in the panel's own terminal"})
    report = partial(agy_login.state_in, request.app.state.session_manager, attempts.sign_in, settings.get_state_dir())
    manager, account_id = request.app.state.session_manager, reading.login.account_id
    if anyway:
        proof = partial(attempts.still_seen, account_id)
    elif reading.facts.arrived:
        proof = partial(agy_login.is_arrived, manager, attempts.sign_in, attempts, account_id)
    else:
        proof = attempts.still_holds
    return (await provider_agy_routes.capture_login(reading.login.account_id, report=report, proof=proof))["account_id"]


async def _add_codex() -> str:
    from src.core.launch_wrappers.family_defaults import unique_id

    taken = {account.id for account in await provider_ledger_routes._stored_accounts()}
    account_id = unique_id("codex", taken)
    body = ProviderAccountWrite(name=account_id.replace("-", " "), provider="codex", managed=False)
    return (await provider_ledger_routes.put_provider_account(account_id, body)).id


@router.post("/{provider}/finish", response_model=ProviderSetupState)
async def finish_provider_setup(provider: ProviderKind, request: Request, body: Optional[ProviderSetupFinish] = None) -> ProviderSetupState:
    """The panel is done, or the owner canceled: forget what was started and close the terminals it opened.

    An antigravity session that got past signing in stays open, because it is an ordinary session the owner can work in. The only
    account this ever removes is ``created_account_id``, and only when the server itself saw that row being created during this add and
    it provably never signed in.
    Example: POST /provider-ledger/setup/claude/finish -> {"next": "sign_in", "session_id": null, ...}
    """
    async with _PRESS:
        await _state(request, provider)
        attempts = BOOK.of(provider)
        await _close(request, attempts.install)
        await _close_sign_in(request, provider, attempts.sign_in)
        if provider == "antigravity":
            auto_capture.disarm()
        BOOK.clear(provider)
        await asyncio.to_thread(BOOK.save)
        if body and body.created_account_id in attempts.created:
            await _remove_unsigned(request, provider, body.created_account_id)
        return await _state(request, provider)


async def _remove_unsigned(request: Request, provider: str, account_id: str) -> None:
    account = next((a for a in await provider_ledger_routes._stored_accounts() if a.id == account_id and a.provider == provider), None)
    if account is None or not account.managed or await asyncio.to_thread(login_files.login_file, account) not in ("absent", "no"):
        return
    row = next((r for r in poller.snapshot().accounts if r.id == account_id), None)
    if row is not None and row.credential_state not in ("missing", "unknown"):
        return
    try:
        await provider_account_removal_routes.delete_provider_account(account_id, request)
    except HTTPException as exc:
        logger.warning("provider_setup_row_kept", account_id=account_id, status=exc.status_code)
