
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import structlog

from src.api.request_log import flush_rollup
from src.config import settings
from src.core.boot.steps import BootStep, teardown_slot

if TYPE_CHECKING:
    from src.core.boot.context import BootContext

logger = structlog.get_logger()


@dataclass
class _HostHandle:

    host: Optional[object] = None


def settle_feature_defaults(state_dir: Path, fresh_install: bool) -> None:
    from src.core.mcp import family_signals
    from src.plugins.host.default_off_migration import migrate as migrate_default_off

    try:
        migrate_default_off(state_dir, fresh_install, {"share": lambda: True, "messaging": family_signals.messaging_provider_stored})
    except OSError as exc:
        logger.error("feature_default_migration_failed", error=f"{type(exc).__name__}: {exc}")


def _run_one_time_migrations(ctx: "BootContext", state_dir: Path) -> None:
    from src.plugins.host.state import StateWriteFailed
    from src.plugins.host.split_migration import migrate as migrate_split_plugins

    config_path = Path(settings.auth_config_file).expanduser()
    fresh_install = ctx.datastore_state.fresh_install
    from src.plugins.host.renamed_entry import migrate as migrate_renamed_entries

    migrate_renamed_entries(state_dir)
    from src.plugins.host.renamed_files import migrate as migrate_renamed_files

    migrate_renamed_files(state_dir)
    try:
        migrate_split_plugins(state_dir, config_path, fresh_install)
    except (OSError, ValueError) as exc:
        logger.error("cplug_split_migration_failed", error=f"{type(exc).__name__}: {exc}")
    from src.plugins.host.vault_location_migration import migrate as migrate_vault_location

    try:
        migrate_vault_location(state_dir, config_path)
    except StateWriteFailed as exc:
        logger.error("vault_location_migration_failed", error=f"{type(exc).__name__}: {exc}")
    settle_feature_defaults(state_dir, fresh_install)
    from src.plugins.host.plugin_fold import migrate as migrate_folded_plugins

    try:
        migrate_folded_plugins(state_dir)
    except StateWriteFailed as exc:
        logger.error("cplug_fold_migration_failed", error=f"{type(exc).__name__}: {exc}")


def _host_steps() -> list[BootStep]:
    held = _HostHandle()

    async def start(ctx: "BootContext") -> None:
        app = ctx.app
        from src.plugins.host import runtime as cplugs_host

        held.host = cplugs_host.install(app, settings.get_state_dir())
        state_dir = held.host.state_dir

        def retired() -> None:
            from src.plugins.host.legacy_disabled import import_disabled_plugins

            import_disabled_plugins(
                state_dir,
                app.state.ui_preferences_store.read()["values"].get("disabled_plugins") or [],
                {d.id: d.manifest for d in cplugs_host.definitions()},
            )
            from src.core.approvals import beast_grid_migration, beast_lifecycle

            beast_grid_migration.migrate(state_dir, Path(settings.auth_config_file).expanduser())
            beast_lifecycle.start(state_dir)
            from src.core.crosstalk import card_prefs_migration

            card_prefs_migration.migrate(state_dir, app.state.ui_preferences_store)
            _run_one_time_migrations(ctx, state_dir)

        from src.plugins.host import registry_boot

        outcome = registry_boot.run(state_dir, retired=retired)
        logger.info("plugin_registry_boot", action=outcome.action, detail=outcome.detail, read_only=outcome.read_only)
        from src.plugins.host import retired_profiles

        retired_profiles.retire_old_profiles(state_dir)
        from src.core.app_alerts import service as alert_service
        from src.plugins.host import renamed

        renamed.alert_shadowed_installs(state_dir, cplugs_host.definitions(), alert_service.raise_alert)
        renamed.alert_stuck_carries(state_dir, cplugs_host.definitions(), alert_service.raise_alert)
        await held.host.start()

    async def stop(ctx: "BootContext") -> None:
        from src.core.approvals import beast_lifecycle
        from src.plugins.host import runtime as cplugs_host

        await ctx.stop_part("cplugs_host", lambda: cplugs_host.host_for(ctx.app).stop())
        await ctx.stop_part("beast_lifecycle", lambda: beast_lifecycle.stop(held.host.state_dir))

    async def start_sidecar(ctx: "BootContext") -> None:
        await _start_sidecar(ctx, held.host)

    return [
        BootStep(name="plugin_host", order=650, stop_parts=("cplugs_host", "beast_lifecycle"), start=start, stop=stop, stop_order=teardown_slot(3)),
        BootStep(name="sidecar_runtime", order=660, start=start_sidecar, stop=_stop_sidecar, stop_order=teardown_slot(2)),
    ]


async def _start_sidecar(ctx: "BootContext", host: object) -> None:
    from src.plugins.host import sidecar_boot

    app = ctx.app
    app.state.sidecar_runtime = await sidecar_boot.boot(host, app, asyncio.get_running_loop())
    refresher = app.state.catalog_index_refresher
    refresher.after_pass = app.state.sidecar_runtime.index.sync
    refresher.hourly_while = app.state.sidecar_runtime.index.third_party_enabled
    ctx.services.catalog.index_cache.after_index_sync = refresher.notify_after_pass


async def _stop_sidecar(ctx: "BootContext") -> None:
    studio_mgr = getattr(ctx.app.state, "plugin_studio_dev", None)
    if studio_mgr is not None and hasattr(studio_mgr, "shutdown"):
        await studio_mgr.shutdown()
    await ctx.app.state.sidecar_runtime.stop()


def _start_card_push(ctx: "BootContext") -> None:
    from src.core.crosstalk import card_push as crosstalk_card_push

    crosstalk_card_push.install(
        ctx.app.state.event_hub.publish, asyncio.get_running_loop(), ctx.app.state.ui_preferences_store.read,
    )


def _stop_card_push(_ctx: "BootContext") -> None:
    from src.core.crosstalk import card_push as crosstalk_card_push

    crosstalk_card_push.uninstall()


def _tune_gc(ctx: "BootContext") -> None:
    from src.core.perf_hooks import gc_tuning
    from src.core.product_identity import test_mode_enabled
    from src.core.session_rotate import journal as rotate_journal

    ctx.app.state.shutting_down = False
    rotate_journal.schedule_boot_recovery(ctx.app.state)
    if test_mode_enabled():
        gc_tuning.tune_after_startup()
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        gc_tuning.tune_after_startup()
        return
    loop.call_later(8.0, gc_tuning.tune_after_startup)


def _flush_request_log(ctx: "BootContext") -> None:
    ctx.app.state.shutting_down = True
    flush_rollup()


def steps() -> list[BootStep]:
    return [
        *_host_steps(),
        BootStep(name="crosstalk_card_push", order=670, start=_start_card_push, stop=_stop_card_push,
                 stop_order=teardown_slot(4)),
        BootStep(name="gc_tuning", order=680, start=_tune_gc),
        BootStep(name="request_log_rollup", order=690, stop=_flush_request_log, stop_order=teardown_slot(1)),
    ]
