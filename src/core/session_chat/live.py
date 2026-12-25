
from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, Optional

import structlog

from src.core.session_chat.ports import ChatRefused, FeedPage, Mark, Subject, Target, WakeFailed
from src.core.session_delivery import bring_up, port
from src.core.session_delivery.one_shot import ADAPTER_NAME, TmuxPasteAdapter, to_port_refusal
from src.core.timeline import cursor as cursors, files, prompts, reading, resolve
from src.core.timeline.extract import MAX_LINE_BYTES
from src.core.timeline.model import FAMILY_CLAUDE, FILE_KEY_MAIN, Kind, TimelineEvent
from src.core.transcript_manifest.tail import line_serial

log = structlog.get_logger(__name__)

MARK_WINDOW_BYTES: int = 1024 * 1024
NEWLINE: bytes = b"\n"
NOT_FOUND: str = "session_not_found"
STARTING: str = "session_starting"


class FeedUnavailable(OSError):
    pass


def _last_boundary(real: str, size: int) -> int:
    if size == 0:
        return 0
    low = max(0, size - MARK_WINDOW_BYTES)
    with open(real, "rb") as handle:
        handle.seek(low)
        window = handle.read(size - low)
    cut = window.rfind(NEWLINE)
    if cut < 0:
        if low == 0:
            return 0
        raise FeedUnavailable("the last line of the transcript is longer than the mark window")
    return low + cut + 1


def _serial_ending_at(real: str, offset: int) -> Optional[str]:
    if offset == 0:
        return None
    start = cursors.line_start_before(real, offset)
    if start is None:
        raise FeedUnavailable("the line before the mark is not readable")
    with open(real, "rb") as handle:
        handle.seek(start)
        body = handle.read(offset - start - 1)
    return line_serial(body)


class TimelineFeed:

    def __init__(self, read_row: Optional[Callable[[str], Any]] = None, locate: Optional[Callable[[str, Optional[str]], str]] = None) -> None:
        self._read_row, self._locate = read_row, locate or files.main_file
        self._dirs: Dict[str, Optional[str]] = {}

    def _row(self, session_uuid: str) -> Any:
        from src.core.bookmarks import rows  # noqa: PLC0415
        from src.core.bookmarks.errors import BookmarkError  # noqa: PLC0415

        try:
            row = (self._read_row or rows.read_row)(session_uuid)
        except BookmarkError as exc:
            raise FeedUnavailable(str(exc)) from exc
        self._dirs[session_uuid] = row.working_dir
        return row

    def _main(self, session_uuid: str, conv: str) -> str:
        from src.core.bookmarks.errors import BookmarkError  # noqa: PLC0415

        folder = self._dirs[session_uuid] if session_uuid in self._dirs else self._row(session_uuid).working_dir
        try:
            return self._locate(conv, folder)
        except BookmarkError as exc:
            raise FeedUnavailable(str(exc)) from exc

    def current_conv(self, session_uuid: str) -> Optional[str]:
        return self._row(session_uuid).claude_session_uuid

    def mark(self, session_uuid: str) -> Mark:
        from src.core.bookmarks.errors import TranscriptUnavailable  # noqa: PLC0415

        conv = self.current_conv(session_uuid)
        if conv is None:
            return Mark(None, 0, None)
        try:
            real = self._main(session_uuid, conv)
        except FeedUnavailable as exc:
            if not isinstance(exc.__cause__, TranscriptUnavailable):
                raise
            return Mark(conv, 0, None)
        boundary = _last_boundary(real, os.stat(real).st_size)
        return Mark(conv, boundary, _serial_ending_at(real, boundary))

    def read(self, session_uuid: str, conv: str, after: int, serial: Optional[str]) -> FeedPage:
        real = self._main(session_uuid, conv)
        cursor = cursors.Cursor(conv, FILE_KEY_MAIN, after, serial or "") if after else None
        page = reading.read_forward(real, conv, FILE_KEY_MAIN, cursor, family=FAMILY_CLAUDE)
        return FeedPage(events=page.events, end=page.end, serial=page.last_serial, at_end=page.at_end, reset=page.reset)

    def text_of(self, session_uuid: str, event: TimelineEvent) -> Optional[str]:
        try:
            real = self._main(session_uuid, event.pos.conv)
            start = cursors.line_start_before(real, event.pos.offset)
            if start is None or event.pos.offset - start > MAX_LINE_BYTES:
                return None
            with open(real, "rb") as handle:
                handle.seek(start)
                record = json.loads(handle.read(event.pos.offset - start - 1))
        except (OSError, ValueError):
            return None
        return _record_text(record, event.kind) if isinstance(record, dict) else None


def _record_text(record: Dict[str, Any], kind: Kind) -> Optional[str]:
    if kind is Kind.QUEUE:
        return prompts.text_of(record.get("content"))
    if record.get("type") == "attachment" and isinstance(record.get("attachment"), dict):
        return prompts.text_of(record["attachment"].get("prompt"))
    return prompts.user_text(record) if kind is Kind.PROMPT else None


class PasteOnlyAdapter:

    name: str = ADAPTER_NAME
    outbound_states = TmuxPasteAdapter.outbound_states

    def __init__(self, app_state: Any) -> None:
        self._app_state = app_state

    async def deliver(self, session_id: str, item: port.SessionInput) -> port.Receipt:
        from src.core.sessions import guarded_paste  # noqa: PLC0415

        if not isinstance(item, port.TextInput):
            raise port.DeliveryRefused(self.name, port.INPUT_KIND_UNSUPPORTED, f"{type(item).__name__} is not built yet", session_id)
        options = guarded_paste.GateOptions(fresh_dialog_check=True, require_empty_input=True, last_check=item.last_check)
        try:
            sent = await guarded_paste.paste_through_gates(self._app_state, session_id, item.text, options)
        except guarded_paste.PasteRefused as refusal:
            raise to_port_refusal(refusal) from refusal
        return port.PositionalReceipt(adapter=self.name, sent_at_pos=None, body_norm=port.normalize_body(sent.sent_text),
                                      delivered_via=port.VIA_PASTE)


class LiveHost:

    def __init__(self, app: Any) -> None:
        self.app = app
        self.adapter = PasteOnlyAdapter(app.state)

    async def resolve(self, key: str) -> Subject:
        from src.core.bookmarks.errors import BookmarkError  # noqa: PLC0415

        manager = self.app.state.session_manager
        publisher = getattr(self.app.state, "listing_publisher", None)
        listing = resolve.pushed_listing(publisher, manager) if publisher is not None else None
        try:
            resolved = await resolve.resolve(manager, key, listing)
        except BookmarkError as exc:
            code = getattr(exc, "code", NOT_FOUND)
            if code == NOT_FOUND and not getattr(manager, "boot_readopt_finished", True):
                raise ChatRefused(STARTING, "the app is still starting; try again in a moment") from exc
            raise ChatRefused(code, str(exc)) from exc
        return Subject(resolved.row.session_uuid, resolved.row_family)

    async def target(self, session_uuid: str) -> Optional[Target]:
        from src.core.session_delivery.cards import session_cards  # noqa: PLC0415

        card = (await session_cards(self.app)).get(session_uuid)
        if card is None:
            return None
        return Target(session_id=str(card["id"]), asleep=bool(card.get("asleep")), dead=card.get("status") == "dead")

    def forget_listing(self) -> None:
        from src.core.mcp.protocol import BatchView  # noqa: PLC0415

        BatchView(self.app.state.session_manager, self.app).fresh()

    async def row_state(self, session_uuid: str) -> Optional[str]:
        import asyncio  # noqa: PLC0415

        from src.core.bookmarks import rows  # noqa: PLC0415
        from src.core.bookmarks.errors import BookmarkError  # noqa: PLC0415
        from src.core.db import DatastoreUnreadableError  # noqa: PLC0415

        try:
            return await asyncio.to_thread(rows.listing_state, session_uuid)
        except (BookmarkError, DatastoreUnreadableError, OSError) as exc:
            log.warning("session_chat_row_unread", error_type=type(exc).__name__)
            return None

    async def label(self, session_uuid: str) -> Optional[str]:
        from src.core.session_delivery.cards import session_cards  # noqa: PLC0415

        card = (await session_cards(self.app)).get(session_uuid)
        return str(card["name"]) if card is not None and card.get("name") else None

    async def wake(self, session_uuid: str) -> None:
        try:
            await bring_up.wake_by_uuid(bring_up.ops_for_app(self.app.state), session_uuid)
        except bring_up.BringUpFailed as exc:
            raise WakeFailed(str(exc)) from exc

    async def submit_box(self, session_id: str, body: str) -> None:
        raise port.DeliveryRefused(ADAPTER_NAME, "send_it_unavailable", "send it from the terminal, or send the message again", session_id)

    async def box_holds_body(self, session_id: str, body: str) -> Optional[bool]:
        return None

    async def press_key(self, key: str, name: str) -> Dict[str, Any]:
        from src.core.session_chat import keys  # noqa: PLC0415

        return await keys.press_key(self, self.app, key, name)
