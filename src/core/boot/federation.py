
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import structlog

from src.config import settings
from src.core import resource_push
from src.core.boot import quiet_gate
from src.core.boot.steps import BootStep, FailureMode, teardown_slot
from src.core.boot.teardown import stop_task
from src.core.setup_state import current_setup_state

if TYPE_CHECKING:
    from src.core.boot.context import BootContext

logger = structlog.get_logger()

_FEDERATION_SWALLOW = "startup must never fail on federation; a missing dns_sd, socket or peer is a named state, not a dead server"
_CACHED_LABEL: Optional[str] = None


def _cached_this_label() -> str:
    global _CACHED_LABEL
    if _CACHED_LABEL is None:
        from src.core.computers.this_label import this_label

        _CACHED_LABEL = this_label()
    return _CACHED_LABEL


@dataclass
class _LinkHandles:

    listener: Optional[object] = None
    pair_socket: Optional[object] = None
    events_task: Optional["asyncio.Task[None]"] = None
    notification_sync_task: Optional["asyncio.Task[None]"] = None
    pack_machines_task: Optional["asyncio.Task[None]"] = None
    pack_maintain_task: Optional["asyncio.Task[None]"] = None
    pack_jobs_task: Optional["asyncio.Task[None]"] = None
    computers_rt: Optional[object] = None


@dataclass
class _DiscoveryHandle:

    discovery: Optional[object] = None


def _discovery_steps() -> list[BootStep]:
    held = _DiscoveryHandle()

    async def start(ctx: "BootContext") -> None:
        from src.core.federation.discovery import Discovery, testslot_instance_name
        from src.core.hosts.machine_identity import ioreg_platform_uuid

        from src.core.computers import runtime as _computers_runtime
        from src.core.federation.fed_key import local_fid

        _platform_uuid, _federation_fid, _ = await asyncio.gather(
            asyncio.to_thread(ioreg_platform_uuid),
            asyncio.to_thread(local_fid, settings.get_state_dir()),
            asyncio.to_thread(_cached_this_label),
        )
        _slot_name = testslot_instance_name(os.environ)
        held.discovery = Discovery(
            config_path=Path(settings.auth_config_file).expanduser(),
            fid_provider=lambda: _computers_runtime.advertised_fid() or _federation_fid,
            platform_uuid_provider=lambda: _platform_uuid,
            link_port_provider=_computers_runtime.advertised_link_port,
            label_provider=_cached_this_label,
            members_provider=_computers_runtime.advertised_members,
            advertise_allowed=not os.environ.get("CARNIVORE_SETTINGS_ENV_FILE") or _slot_name is not None,
            **({"name_provider": lambda: _slot_name} if _slot_name else {}),
        )
        ctx.app.state.federation_discovery = held.discovery

    def stop(_ctx: "BootContext") -> None:
        if held.discovery is not None:
            held.discovery.stop()

    return [BootStep(
        name="federation_discovery", order=620, start=start, stop=stop, stop_order=teardown_slot(6),
        failure=FailureMode.DEGRADED, degrades_on=(Exception,), failure_event="federation_discovery_start_failed",
        swallow_reason=_FEDERATION_SWALLOW,
    )]


def _byoai_feature_steps() -> list[BootStep]:

    def start(ctx: "BootContext") -> None:
        from src.core.skill_manager import card_art as _skill_card_art

        _skill_card_art.register_feature()
        from src.core.skill_manager import card_summary as _skill_card_summary

        _skill_card_summary.register_feature()
        from src.core.automations import schedule_nl as _automations_schedule_nl

        _automations_schedule_nl.register_feature()
        from src.core.argent import classifier as _argent_classifier

        _argent_classifier.register_feature()
        from src.core.argent import summarizer as _argent_summarizer

        _argent_summarizer.register_feature()
        from src.core.approvals import response_questions as _response_questions

        _response_questions.register_feature()
        from src.api.skill_card_art_backfill import queue_missing as _queue_card_art

        async def _backfill_card_art() -> None:
            async with quiet_gate.turn() as run:
                if run:
                    await _queue_card_art(ctx.app)

        ctx.app.state.card_art_backfill = asyncio.create_task(_backfill_card_art())

    return [BootStep(name="byoai_features", order=630, start=start)]


async def _start_link(ctx: "BootContext", held: _LinkHandles) -> None:
    app = ctx.app
    from src.api import peer_auth as _peer_auth
    from src.core.federation import peer_links as _peer_links
    from src.core.federation.peer_listener import PeerListener, socket_path_for
    from src.core.hosts.ssh_master import default_instance_tag

    _fed_dir = Path.home() / ".carnivore" / "fed"
    held.listener = PeerListener(app, socket_path_for(_fed_dir, default_instance_tag()))
    await held.listener.start()
    from src.core.pack.machines import capabilities as _mesh_switch

    if _mesh_switch.mesh_on():
        from src.core.federation import mesh_listener as _mesh_listener

        try:
            await _mesh_listener.start(app)
        except (RuntimeError, OSError) as exc:
            from src.core.computers.link_listener import failure_fields

            logger.error("mesh_listener_start_failed", **failure_fields(exc))
    from src.core.federation.pair_socket import PairSocket

    held.pair_socket = PairSocket(str(_fed_dir / f"pair-{default_instance_tag()}.sock"), settings.get_state_dir())
    await held.pair_socket.start()
    _peer_links.LINKS = _peer_links.PeerLinks(open_db=_peer_auth.open_db, listener_path=held.listener.path)
    from src.api.door_auth import door_login_tokens, door_totp_ok
    from src.core.computers.runtime import ComputersRuntime, LazyPack
    from src.core import version as _version
    from src.core.pack.machines import runtime as _pack_machines

    door_file_name = f"door-{default_instance_tag()}.sock"
    app.state.door_file_name = door_file_name
    _label = await asyncio.to_thread(_cached_this_label)
    held.computers_rt = ComputersRuntime(
        open_db=_peer_auth.open_db, pack=LazyPack(_pack_machines.wiring), fed_dir=_fed_dir,
        listener_path=held.listener.path, config_path=Path(settings.auth_config_file).expanduser(),
        host=settings.host, label=_label, app_version=_version.resolve_version(),
        door_path=str(_fed_dir / door_file_name), door_totp_ok=door_totp_ok,
        door_login=door_login_tokens, refresh_store=lambda: app.state.refresh_store,
        setup_status=lambda: current_setup_state().status,
        discovery=lambda: getattr(app.state, "federation_discovery", None), notify=resource_push.notify,
        phone_link=lambda: getattr(app.state, "phone_link", None), link_domain=ctx.auth_cfg.relay.link_domain)
    await held.computers_rt.prepare(_peer_links.LINKS)
    await _peer_links.LINKS.boot()
    await _start_pack_layer(ctx, held)


async def _start_pack_layer(ctx: "BootContext", held: _LinkHandles) -> None:
    app = ctx.app
    services = ctx.services
    from src.api import peer_auth as _peer_auth
    from src.core import version as _version
    from src.core.federation import peer_events as _peer_events
    from src.core.federation import peer_links as _peer_links
    from src.core.pack.machines import runtime as _pack_machines
    from src.core.pack.rollup_import import relay_export as _relay_export
    from src.core.stats import rollup as _stats_rollup


    held.events_task = asyncio.create_task(_peer_events.run(app.state, _peer_auth.open_db), name="federation-peer-events")
    from src.core.notifications.sync import runtime as _notify_sync

    held.notification_sync_task = _notify_sync.start(app.state, _peer_auth.open_db)
    held.pack_machines_task = _pack_machines.start(
        _peer_auth.open_db, lambda: _peer_links.LINKS, label=_cached_this_label(), app_version=_version.resolve_version(),
        state_dir=lambda: str(settings.get_state_dir()),
        pipeline_rev=lambda: {**_stats_rollup.advertised_revisions(getattr(app.state, "stats_store", None)),
                              **_relay_export.advertised(_peer_auth.open_db)})
    from src.core.pack.relay import runtime as _pack_relay

    _pack_relay.start(_peer_auth.open_db, lambda: _peer_links.LINKS, lambda: getattr(app.state, "session_manager", None))
    from src.core.argent import pair_sync as _argent_pair

    _argent_pair.start(lambda: _peer_links.LINKS)
    from src.core.pack.skills import wiring as _pack_skills

    from src.core.pack.skills.watch import raise_open_file_limit as _raise_nofile

    _raise_nofile()
    _pack_skills.start(lambda: _peer_links.LINKS, services)
    from src.core.pack.globalsync import wiring as _pack_global_sync

    _pack_global_sync.start(_peer_auth.open_db, lambda: _peer_links.LINKS, app_state=app.state)
    from src.core.pack.placement import enhanced as _pack_placement_ai, maintain as _pack_maintain

    _pack_placement_ai.register_feature()
    held.pack_maintain_task = _pack_maintain.start(app, _pack_machines.wiring())
    from src.core.pack.jobs import boot as _pack_jobs

    held.pack_jobs_task = _pack_jobs.start(app)
    from src.api import pack_copy_sync as _pack_copy_sync

    _pack_copy_sync.subscribe(app.state)
    await held.computers_rt.start()


async def _stop_link(ctx: "BootContext", held: _LinkHandles) -> None:
    if held.computers_rt is not None:
        await ctx.stop_part("computers_runtime", held.computers_rt.stop)
    await stop_task(held.pack_jobs_task, wait=False)
    await stop_task(held.pack_maintain_task, wait=False)
    from src.api import pack_copy_sync as _pack_copy_sync_stop

    await ctx.stop_part("pack_copy_sync", _pack_copy_sync_stop.unsubscribe)
    await stop_task(held.pack_machines_task, wait=False)
    await stop_task(held.notification_sync_task, wait=False)
    if held.events_task is not None:
        await stop_task(held.events_task, wait=False)
        from src.core.federation import peer_event_stream as _peer_event_stream

        await ctx.stop_part("peer_event_stream", _peer_event_stream.stop)
    if held.listener is not None:
        from src.core.federation import peer_links as _peer_links

        if _peer_links.LINKS is not None:
            await ctx.stop_part("peer_links", _peer_links.LINKS.shutdown)
            _peer_links.LINKS = None

        async def _stop_listeners() -> None:
            from src.core.computers.link_listener import failure_fields
            from src.core.federation import mesh_listener as _mesh_listener_stop

            try:
                await _mesh_listener_stop.stop()
            except (RuntimeError, OSError) as exc:
                logger.error("mesh_listener_stop_failed", **failure_fields(exc))
            await held.listener.stop()

        await ctx.stop_part("federation_listener", _stop_listeners)
        if held.pair_socket is not None:
            await ctx.stop_part("federation_pair_socket", held.pair_socket.stop)


def _link_steps() -> list[BootStep]:
    held = _LinkHandles()

    async def start(ctx: "BootContext") -> None:
        await _start_link(ctx, held)

    async def stop(ctx: "BootContext") -> None:
        await _stop_link(ctx, held)

    return [BootStep(
        name="federation_link", order=640, stop_parts=("computers_runtime", "pack_copy_sync", "peer_event_stream", "peer_links", "federation_listener", "federation_pair_socket"), start=start, stop=stop, stop_order=teardown_slot(5),
        failure=FailureMode.DEGRADED, degrades_on=(Exception,), failure_event="federation_link_start_failed",
        swallow_reason=_FEDERATION_SWALLOW, stop_after_failed_start=True,
    )]


def steps() -> list[BootStep]:
    return [*_discovery_steps(), *_byoai_feature_steps(), *_link_steps()]
