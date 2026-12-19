
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable, Dict, List, Mapping, Optional

import structlog

from src.config import settings
from src.core.channel_plugin.approval import plugin_approved
from src.core.mcp.channel_launch_probe import PROBE_TIMEOUT_S
from src.config.mcp_launch import CHANNEL_HEADER, CHANNEL_HEADER_VALUE, CHANNEL_LAUNCH_HEADER, CHANNEL_PLUGIN, CHANNEL_PLUGIN_HEADER, LAUNCH_PLUGIN, SERVER_NAME

logger = structlog.get_logger()

SOURCE_DEV = SERVER_NAME
SOURCE_PLUGIN = f"plugin:{CHANNEL_PLUGIN}:{SERVER_NAME}"
CHANNEL_SOURCES = (SOURCE_DEV, SOURCE_PLUGIN)
_TAG_OPEN = re.compile(r'<channel source="([^"]*)"')


def opens_channel_tag(text: str) -> bool:
    match = _TAG_OPEN.match(text.lstrip())
    return match is not None and match.group(1) in CHANNEL_SOURCES


CAPABILITY = "claude/channel"
METHOD = "notifications/claude/channel"
TOOLS_CHANGED_METHOD = "notifications/tools/list_changed"
STREAM_MAX_S = 600.0
KEEPALIVE_S = 15.0
RETRY_MS = 1000
MAX_QUEUED = 64
GRACEFUL_SHUTDOWN_S = 2


def channels_enabled() -> bool:
    try:
        return bool(settings.load_auth_config().mcp.channels)
    except (ValueError, OSError) as exc:
        logger.warning("mcp_channels_config_unreadable", error=type(exc).__name__)
        return False


def channel_requested(headers: Mapping[str, str]) -> bool:
    return headers.get(CHANNEL_HEADER.lower()) == CHANNEL_HEADER_VALUE


def plugin_requested(headers: Mapping[str, str]) -> bool:
    return headers.get(CHANNEL_PLUGIN_HEADER.lower()) == CHANNEL_HEADER_VALUE


def launch_declared(headers: Mapping[str, str]) -> Optional[str]:
    return headers.get(CHANNEL_LAUNCH_HEADER.lower()) or None


def notification(content: str, meta: Mapping[str, str]) -> dict:
    clean = {k: str(v) for k, v in meta.items() if k.isidentifier() and k.isascii()}
    return {"jsonrpc": "2.0", "method": METHOD, "params": {"content": content, "meta": clean}}


_END: object = object()


@dataclass
class Stream:

    tmux_name: str
    session_id: str
    plugin: bool = False
    eligible: bool = True
    opened_at: float = field(default_factory=time.monotonic)
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=MAX_QUEUED))


class ChannelRegistry:

    def __init__(self) -> None:
        self._streams: Dict[str, List[Stream]] = {}

    def open(self, tmux_name: str, session_id: str, plugin: bool = False, launch: Optional[str] = None) -> Stream:
        eligible = self._eligible(plugin, launch)
        stream = Stream(tmux_name, session_id, plugin=plugin, eligible=eligible)
        self._streams.setdefault(tmux_name, []).append(stream)
        logger.info("mcp_channel_opened", tmux_session=tmux_name, session_id=session_id, plugin=plugin,
                    launch=launch, eligible=eligible, streams=len(self._streams[tmux_name]))
        return stream

    @staticmethod
    def _eligible(plugin: bool, launch: Optional[str]) -> bool:
        return plugin or (launch != LAUNCH_PLUGIN and (launch is not None or not plugin_approved()))

    def apply_pane_launch(self, stream: Stream, launch: Optional[str]) -> None:
        if launch is None or stream.plugin or stream not in self._streams.get(stream.tmux_name, []):
            return
        stream.eligible = self._eligible(False, launch)
        logger.info("mcp_channel_launch_resolved", tmux_session=stream.tmux_name, launch=launch, eligible=stream.eligible)

    def close(self, stream: Stream) -> None:
        rows = self._streams.get(stream.tmux_name, [])
        if stream in rows:
            rows.remove(stream)
        if not rows:
            self._streams.pop(stream.tmux_name, None)
        dropped = stream.queue.qsize()
        if dropped:
            logger.warning("mcp_channel_events_dropped", tmux_session=stream.tmux_name, dropped=dropped)
        logger.info("mcp_channel_closed", tmux_session=stream.tmux_name, session_id=stream.session_id, plugin=stream.plugin,
                    lived_s=round(time.monotonic() - stream.opened_at, 1))

    def end_all(self) -> int:
        count = 0
        for rows in list(self._streams.values()):
            for stream in rows:
                while True:
                    try:
                        stream.queue.put_nowait(_END)
                        break
                    except asyncio.QueueFull:
                        stream.queue.get_nowait()
                count += 1
        return count

    def is_open(self, tmux_name: Optional[str]) -> bool:
        return self._target(tmux_name) is not None

    def _target(self, tmux_name: Optional[str]) -> Optional[Stream]:
        rows = self._streams.get(tmux_name or "", [])
        for wanted in (lambda s: s.plugin, lambda s: s.eligible):
            found = [s for s in rows if wanted(s)]
            if found:
                return found[-1]
        return None

    def count(self) -> int:
        return sum(len(rows) for rows in self._streams.values())

    def push(self, tmux_name: Optional[str], content: str, meta: Mapping[str, str]) -> bool:
        target = self._target(tmux_name)
        if target is None:
            return False
        try:
            target.queue.put_nowait(notification(content, meta))
        except asyncio.QueueFull:
            logger.warning("mcp_channel_queue_full", tmux_session=tmux_name)
            return False
        return True


REGISTRY = ChannelRegistry()


def _sse(message: dict) -> str:
    return "event: message\ndata: " + json.dumps(message, separators=(",", ":")) + "\n\n"


async def _read_pane_launch(registry: ChannelRegistry, stream: Stream, resolve: Callable[[], Optional[str]]) -> None:
    try:
        kind = await asyncio.wait_for(asyncio.to_thread(resolve), timeout=PROBE_TIMEOUT_S)
    except asyncio.TimeoutError:
        logger.warning("mcp_channel_launch_probe_timeout", tmux_session=stream.tmux_name)
        return
    except (OSError, ValueError) as exc:
        logger.warning("mcp_channel_launch_probe_failed", tmux_session=stream.tmux_name, error=type(exc).__name__)
        return
    registry.apply_pane_launch(stream, kind)


async def stream_events(tmux_name: str, session_id: str, registry: Optional[ChannelRegistry] = None,
                        max_s: Optional[float] = None, keepalive_s: Optional[float] = None,
                        fingerprint: Optional[Callable[[], str]] = None, plugin: bool = False,
                        launch: Optional[str] = None, resolve: Optional[Callable[[], Optional[str]]] = None) -> AsyncIterator[str]:
    registry = REGISTRY if registry is None else registry
    max_s = STREAM_MAX_S if max_s is None else max_s
    keepalive_s = KEEPALIVE_S if keepalive_s is None else keepalive_s
    stream = registry.open(tmux_name, session_id, plugin, launch)
    probe = None
    if resolve is not None and launch is None and not plugin:
        probe = asyncio.get_running_loop().create_task(_read_pane_launch(registry, stream, resolve))
    seen = fingerprint() if fingerprint else ""
    deadline = time.monotonic() + max_s
    try:
        yield f"retry: {RETRY_MS}\n\n"
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                while not stream.queue.empty():
                    message = stream.queue.get_nowait()
                    if message is not _END:
                        yield _sse(message)
                return
            try:
                message = await asyncio.wait_for(stream.queue.get(), timeout=min(keepalive_s, left))
            except asyncio.TimeoutError:
                now = fingerprint() if fingerprint else seen
                if now != seen:
                    seen = now
                    yield _sse({"jsonrpc": "2.0", "method": TOOLS_CHANGED_METHOD})
                else:
                    yield ": keepalive\n\n"
                continue
            if message is _END:
                return
            yield _sse(message)
    finally:
        if probe is not None:
            probe.cancel()
        registry.close(stream)
