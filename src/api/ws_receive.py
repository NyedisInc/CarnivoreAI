
import asyncio
import json
import sqlite3

from fastapi import WebSocket, WebSocketDisconnect
import structlog

from src.api.error_response import sentence_for
from src.models import (
    WSMessageType,
    WSPTYResizeMessage,
    WSErrorMessage,
)
from src.api.ws_connections import connection_manager
from src.api.resize_negotiation import apply_negotiated_resize, measured_size_frame
from src.api import ws_repaint
from src.api import terminal_socket_role as socket_role
from src.core import db, viewer_fanout
from src.core.attention import viewer_focus
from src.core.pack.reserve import session_demote
from src.core.session_delivery import input_lock
from src.core.perf_hooks.monitor import PERF
from src.api import ws_viewer_track
from src.api.ws_input_pipeline import InputPipeline
from src.core.budget_hold.gate import live_hold_check
from src.core.budget_hold.submit_detect import SubmitDetector
from src.models.websocket import HoldRefusedMessage

logger = structlog.get_logger()

MICRO_FLAP_MAX_ROW_DELTA = 3
MICRO_FLAP_WINDOW_SECONDS = 2.0
MICRO_FLAP_DEBOUNCE_SECONDS = 0.25


async def _peer_swarm_body(websocket: WebSocket, session_manager, session_id) -> "int | None":
    if (getattr(websocket, 'scope', None) or {}).get('peer_grant') is None:
        return None
    from src.core.swarm import delivery
    info = await session_manager.get_session_info(session_id=session_id)
    row_id = getattr(info, 'session_row_id', None)
    try:
        return row_id if await asyncio.to_thread(delivery.is_swarm_body, row_id) else None
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError):
        return row_id


async def _record_peer_keys(row_id: int, session_id) -> bool:
    from src.core.swarm import delivery
    try:
        await asyncio.to_thread(delivery.record_for_session_row, row_id, 'send_keys', f'peer_keys:{session_id}')
        return True
    except (db.DatastoreUnreadableError, sqlite3.Error, OSError) as exc:
        logger.warning('peer_keys_record_failed', session_id=session_id, error_type=type(exc).__name__)
        return False


async def receive_messages(
    websocket: WebSocket, session_manager, session_id=None, stream=None,
    role: socket_role.TerminalSocketRole = socket_role.PRIMARY_ROLE,
):
    swarm_row_id = await _peer_swarm_body(websocket, session_manager, session_id)

    def report_input_failure(exc: Exception, length: int) -> None:
        logger.error(
            "input_failed",
            error=(exc.reason if isinstance(exc, UnicodeDecodeError) else str(exc)),
            length=length,
        )
        if viewer_fanout.is_viewer_stream(stream):
            viewer_fanout.offer_text(
                stream,
                WSErrorMessage(error="input_failed", message=sentence_for("input_failed", 500)).model_dump_json(),
            )

    hold_detector = SubmitDetector()

    async def deliver_input(text: str) -> None:
        held = await live_hold_check(session_manager, session_id, text, hold_detector)
        if held.held:
            if viewer_fanout.is_viewer_stream(stream):
                viewer_fanout.offer_text(stream, HoldRefusedMessage(item=held.item).model_dump_json())
            text = held.passable
            if not text:
                return
        tmux_name = session_manager.tmux_name_for(session_id)
        async def send(keys: str) -> object:
            return await session_manager.send_input(keys, session_id=session_id)

        if input_lock.admit(tmux_name, text, send) is input_lock.Admission.PASS:
            await session_manager.send_input(text, session_id=session_id)
        if text:
            ws_viewer_track.typed(websocket, session_id)
            session_demote.note_viewer_input(tmux_name)
        if websocket.scope.get('peer_grant') is None and text:
            from src.core.crosstalk.contacts import schedule_owner_input
            from src.core.sessions import ghost_mode
            schedule_owner_input(websocket.app, session_id)
            ghost_mode.schedule_owner_takeover(websocket.app, session_id, text)

    pipeline = InputPipeline(deliver_input, report_input_failure)
    pending_resize_task: "asyncio.Task | None" = None
    last_resize_dims: "tuple[int, int] | None" = None
    last_resize_at: float = 0.0

    async def _apply_resize(cols: int, rows: int, hidden: bool) -> None:
        nonlocal last_resize_dims, last_resize_at
        try:
            await apply_negotiated_resize(
                session_manager, session_id, websocket,
                cols, rows,
                connection_manager,
                hidden=hidden,
            )
            if not hidden:
                last_resize_dims = (cols, rows)
                last_resize_at = asyncio.get_running_loop().time()
            if session_id and not hidden and viewer_fanout.is_viewer_stream(stream):
                frame = await measured_size_frame(
                    websocket.app.state.services.registry.get_backend(session_id))
                if frame is not None:
                    viewer_fanout.offer_text(stream, frame)
        except Exception as e:
            logger.error("resize_failed", error=str(e), error_type=type(e).__name__, exc_info=True, session_id=session_id)

    async def _deferred_resize(cols: int, rows: int, hidden: bool) -> None:
        try:
            await asyncio.sleep(MICRO_FLAP_DEBOUNCE_SECONDS)
            await _apply_resize(cols, rows, hidden)
        except asyncio.CancelledError:
            return
    try:
        while True:
            try:
                message = await websocket.receive()

                if "bytes" in message:
                    data = message["bytes"]
                    if not role.accepts_input:
                        socket_role.refuse_frame(
                            session_id, socket_role.REASON_BINARY_INPUT)
                        continue
                    logger.debug("pty_input_received", data_len=len(data))
                    if PERF.enabled:
                        PERF.record_ws("terminal_in", "pty_input", len(data), str(session_id))
                    if swarm_row_id is not None and not await _record_peer_keys(swarm_row_id, session_id):
                        continue
                    try:
                        await pipeline.submit(data.decode('utf-8'))
                    except UnicodeDecodeError as e:
                        report_input_failure(e, len(data))

                elif "text" in message:
                    data = message["text"]
                    try:
                        msg = json.loads(data)
                        msg_type = msg.get("type")

                        if (msg_type == WSMessageType.PTY_RESIZE
                                and not role.negotiates_size):
                            socket_role.refuse_frame(
                                session_id, socket_role.REASON_PTY_RESIZE)
                        elif msg_type == WSMessageType.PTY_RESIZE:
                            resize_msg = WSPTYResizeMessage(**msg)
                            logger.info(
                                "terminal_resize_request",
                                session_id=session_id,
                                cols=resize_msg.cols,
                                rows=resize_msg.rows,
                                hidden=resize_msg.hidden,
                            )
                            if pending_resize_task is not None and not pending_resize_task.done():
                                pending_resize_task.cancel()
                                pending_resize_task = None
                            now = asyncio.get_running_loop().time()
                            is_micro_flap = (
                                not resize_msg.hidden
                                and last_resize_dims is not None
                                and (now - last_resize_at) <= MICRO_FLAP_WINDOW_SECONDS
                                and resize_msg.cols == last_resize_dims[0]
                                and 0 < abs(resize_msg.rows - last_resize_dims[1]) <= MICRO_FLAP_MAX_ROW_DELTA
                            )
                            if is_micro_flap:
                                pending_resize_task = asyncio.create_task(
                                    _deferred_resize(resize_msg.cols, resize_msg.rows, resize_msg.hidden)
                                )
                            else:
                                await _apply_resize(resize_msg.cols, resize_msg.rows, resize_msg.hidden)

                        elif msg_type == WSMessageType.REPAINT:
                            await ws_repaint.repaint(websocket, session_id, stream)

                        elif msg_type == WSMessageType.VIEWER_FOCUS:
                            if session_id and isinstance(msg.get("focused"), bool):
                                viewer_focus.report_focus(
                                    session_manager, session_id, websocket, msg["focused"],
                                    marks_viewed=role.marks_viewed,
                                    app_state=websocket.app.state)

                        elif msg_type == WSMessageType.PAUSE and viewer_fanout.is_viewer_stream(stream):
                            stream.paused = True
                        elif msg_type == WSMessageType.RESUME and viewer_fanout.is_viewer_stream(stream):
                            if getattr(stream, "paused", False):
                                await ws_repaint.resume(websocket, session_id, stream)

                        elif msg_type == WSMessageType.PING:
                            if viewer_fanout.is_viewer_stream(stream):
                                viewer_fanout.offer_text(
                                    stream, json.dumps({"type": WSMessageType.PONG})
                                )

                    except json.JSONDecodeError:
                        logger.warning("invalid_json_received", length=len(data))
                    except Exception as e:
                        logger.error("message_processing_error", error=str(e), error_type=type(e).__name__, exc_info=True, session_id=session_id)

            except RuntimeError as e:
                if "Cannot call \"receive\" once a disconnect message has been received" in str(e):
                    logger.debug("websocket_already_disconnected", error=str(e))
                    break
                else:
                    logger.error("receive_error", error=str(e), error_type=type(e).__name__, session_id=session_id)
                    raise
            except Exception as e:
                logger.error("receive_error", error=str(e), error_type=type(e).__name__, exc_info=True, session_id=session_id)
                raise

    except WebSocketDisconnect:
        raise
    except Exception as e:
        logger.error("receive_messages_error", error=str(e), error_type=type(e).__name__, exc_info=True, session_id=session_id)
        raise
    finally:
        if pending_resize_task is not None and not pending_resize_task.done():
            pending_resize_task.cancel()
        await pipeline.close()
