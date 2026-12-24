
from __future__ import annotations

import asyncio
import platform
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import structlog

from src.core.notifications import contracts, engine as engine_mod, links, routing_view, styles
from src.core.notifications.cards import live as card_live, sources as card_sources
from src.core.notifications.destinations import migration, switch_origin, tick_backfill
from src.core.notifications.destinations.service import NotificationService, get_service
from src.core.notifications.kinds import apns, registry, webpush
from src.core.notifications.settings_doc import aliases, routes
from src.core.notifications.sources import open_checks
from src.core.session_notification_policy import suppresses_type
from src.core.sessions.agent_update_warn import warn_exc_once

log = structlog.get_logger(__name__)


@dataclass
class Installed:

    engine: Optional[engine_mod.NotifyEngine] = None
    service: Optional[NotificationService] = None
    migration: Optional[migration.MigrationResult] = None


def _computer_name() -> str:
    return platform.node().split(".")[0][:64] or "this computer"


def _subscription_ids(app_state: Any) -> list[str]:
    from src.core.web_push.wiring import sender_for  # noqa: PLC0415

    try:
        return [str(r["id"]) for r in sender_for(app_state).store.list() if r.get("id")]
    except (OSError, ValueError, KeyError) as exc:
        warn_exc_once("notification_install_subscriptions_unreadable", exc)
        return []


async def _run_migration(app_state: Any, service: NotificationService) -> Optional[migration.MigrationResult]:
    from src.config import settings  # noqa: PLC0415

    try:
        return await migration.migrate(
            Path(settings.auth_config_file).expanduser(), service.docs, service.destinations,
            _subscription_ids(app_state), writer=service.routing,
        )
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        log.warning("notification_migration_failed", error_type=type(exc).__name__)
        return None


def _federation_install_id() -> Optional[str]:
    from contextlib import closing  # noqa: PLC0415

    from src.api import peer_auth  # noqa: PLC0415

    try:
        with closing(peer_auth.open_db()) as conn:
            return peer_auth.read_install_id(conn) or None
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        warn_exc_once("notification_install_iid_unreadable", exc)
        return None


async def _migrate_routes(service: NotificationService) -> None:
    iid = await asyncio.to_thread(_federation_install_id)
    if iid is None:
        return
    try:
        written = await asyncio.to_thread(routes.migrate_legacy, service.docs, iid)
    except (OSError, ValueError) as exc:
        log.warning("notification_routes_migration_failed", error_type=type(exc).__name__)
        return
    if written:
        log.info("notification_routes_migrated", routes=written)


def _type_is_quiet(manager: Any, session_id: Optional[str], session_uuid: Optional[str], type_id: str, asks_owner: bool = False) -> bool:
    if session_id and suppresses_type(manager.notification_policy_for(session_id), type_id, needs_you=asks_owner):
        return True
    return bool(session_uuid) and bool(suppresses_type(manager.notification_policy_for_uuid(session_uuid), type_id, needs_you=asks_owner))


async def install(app_state: Any, manager: Any) -> Installed:
    installed = Installed()
    try:
        from src.config import settings  # noqa: PLC0415
        from src.core.mcp import pending  # noqa: PLC0415
        from src.core.native_push.wiring import apns_sender_for  # noqa: PLC0415
        from src.core.web_push.wiring import sender_for  # noqa: PLC0415

        service = get_service(app_state)
        installed.service = service
        routing_view.install_routing(service.routing.view, service.routing)
        styles.install_source(service.docs.snapshot)
        webpush.install_push_sender(lambda: sender_for(app_state))
        apns.install_apns_sender(lambda: apns_sender_for(app_state))
        card_sources.install(card_live.LiveSources(app_state))
        installed.migration = await _run_migration(app_state, service)
        await switch_origin.backfill(service.docs, service.secrets)
        await tick_backfill.backfill_type_ticks(service.docs)
        await asyncio.to_thread(aliases.fold_store, service.docs)
        await _migrate_routes(service)

        async def link_base() -> str:
            return (await links.resolver.resolve(getattr(app_state, "phone_link", None))).base

        engine = engine_mod.NotifyEngine(
            sender_lookup=registry.sender_for,
            is_muted=lambda session_id: bool(manager.notification_policy_for(session_id).suppresses),
            is_uuid_muted=lambda session_uuid: bool(manager.notification_policy_for_uuid(session_uuid).suppresses),
            is_type_quiet=lambda session_id, session_uuid, type_id, asks_owner: _type_is_quiet(manager, session_id, session_uuid, type_id, asks_owner),
            secrets_lookup=service.secrets.get,
            sms_state_dir=settings.get_state_dir(),
            link_base=link_base,
            computer_name=_computer_name,
        )
        await engine.start()
        installed.engine = engine
        engine_mod.install_engine(engine)
        open_checks.register_open_checks(
            engine, lambda: getattr(app_state, "attention_watcher", None), pending.get_store)
        contracts.install_sink(engine.offer)
        from src.core.mcp import events as mcp_events  # noqa: PLC0415

        mcp_disp = mcp_events.get_dispatcher()
        mcp_disp.bind_loop(asyncio.get_running_loop())
        contracts.add_listener(mcp_disp.emit_notify_event)
    except (OSError, ValueError, KeyError, RuntimeError, ImportError) as exc:
        log.warning("notification_install_failed", error_type=type(exc).__name__, error=str(exc)[:200])
        await uninstall(installed)
        installed.engine = None
    return installed


async def uninstall(installed: Optional[Installed]) -> None:
    from src.core.mcp import events as mcp_events  # noqa: PLC0415

    mcp_disp = mcp_events.get_dispatcher()
    contracts.remove_listener(mcp_disp.emit_notify_event)
    await mcp_disp.stop()
    contracts.uninstall_sink()
    engine_mod.install_engine(None)
    routing_view.uninstall_routing()
    styles.install_source(None)
    webpush.install_push_sender(None)
    apns.install_apns_sender(None)
    card_sources.install(None)
    if installed is not None and installed.engine is not None:
        await installed.engine.stop()
