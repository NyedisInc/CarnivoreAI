
from __future__ import annotations

from typing import Any, Optional

import structlog

from src.core.session_delivery import box_guard, input_box, input_lock, port
from src.core.tmux_transport.target import exact_pane_target

logger = structlog.get_logger()

STATE_RETURNED_TO_BOX: str = port.STATE_RETURNED_TO_BOX
STATE_UNCERTAIN: str = port.DISPOSITION_UNCERTAIN


class PasteStoppedError(box_guard.PasteReturnedToBoxError):

    def __init__(self, state: str, reason: str) -> None:
        super().__init__(f"the send stopped before Enter ({reason}); {state}")
        self.state = state
        self.reason = reason


SEND_TIMEOUT_MESSAGE: str = ("the send did not finish in time, so it is not confirmed as sent. it may or may not have landed: "
                             "look at the session before sending it again")


class SendStalledError(PasteStoppedError):

    def __init__(self, reason: str, *, pasted: bool) -> None:
        super().__init__(STATE_UNCERTAIN, reason)
        self.pasted = pasted
        if reason == input_lock.REASON_SEND_TIMEOUT:
            self.args = (SEND_TIMEOUT_MESSAGE,)


async def capture_pane(backend: Any) -> Optional[bytes]:
    rc, out, _ = await backend._run_tmux("capture-pane", "-e", "-p", "-t", exact_pane_target(backend.tmux_session), check=False)
    return out if rc == 0 else None


def box_of(capture: Optional[bytes]) -> Optional[str]:
    return input_box.box_text(capture.decode("utf-8", "replace")) if capture is not None else None


async def read_input_box(backend: Any) -> Optional[str]:
    return box_of(await capture_pane(backend))


class SendGuard:

    def __init__(self, backend: Any, window: input_lock.SendWindow, body: str, family: Optional[str] = None,
                 *, require_box: bool = False) -> None:
        self._backend, self._window, self._body, self._family = backend, window, body, family
        self._guards = require_box or input_box.guards_box(family)

    def _capture_holds_body(self, cap: Optional[bytes]) -> bool:
        if cap is None or not self._guards:
            return False
        text = cap.decode("utf-8", "replace")
        view = input_box.scrolled_view(text)
        if view is not None:
            return input_box.clipped_holds_body(view, self._body)
        box = box_of(cap)
        if box is not None:
            return input_box.box_holds_body(box, self._body)
        open_bottom = input_box.open_bottom_view(text)
        if open_bottom is not None:
            return input_box.box_holds_body(open_bottom, self._body)
        return input_box.clipped_holds_body(input_box.clipped_tail(text), self._body)

    async def _stop(self, reason: str) -> None:
        state = STATE_RETURNED_TO_BOX if self._capture_holds_body(await capture_pane(self._backend)) else STATE_UNCERTAIN
        logger.info("one_shot_send_stopped", tmux_session=self._backend.tmux_session, reason=reason, state=state)
        raise PasteStoppedError(state, reason)

    def settle_stop(self, stop: PasteStoppedError, flushed: bool) -> None:
        if flushed:
            stop.state = STATE_UNCERTAIN
        logger.info("one_shot_send_stop_settled", tmux_session=self._backend.tmux_session, reason=stop.reason, state=stop.state, flushed=flushed)

    async def checkpoint(self) -> None:
        if self._window.aborted:
            await self._stop(self._window.abort_reason or input_lock.REASON_KEY)

    async def checkpoint_after_enter(self) -> bool:
        if not self._window.aborted:
            return False
        if self._guards and box_of(await capture_pane(self._backend)) == "":
            return True
        await self._stop(self._window.abort_reason or input_lock.REASON_KEY)
        return False

    async def before_enter(self, *, allow_empty: bool = False) -> bool:
        cap = await capture_pane(self._backend) if self._guards else None
        state = box_guard.classify_box(cap.decode("utf-8", "replace") if cap is not None else None, self._body) if self._guards else None
        if allow_empty and state == box_guard.BOX_EMPTY:
            return False
        await self.checkpoint()
        if state is None or state == box_guard.BOX_BODY:
            return True
        reason = input_lock.REASON_BOX_UNREAD if state == box_guard.BOX_UNREAD else input_lock.REASON_TERMINAL_INPUT
        self._window.abort(reason)
        await self._stop(reason)
        return True
