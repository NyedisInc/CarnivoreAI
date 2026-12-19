
from __future__ import annotations

from typing import Optional

from src.core.session_delivery import input_box

BOX_BODY: str = "body"
BOX_EMPTY: str = "empty"
BOX_OTHER: str = "other"
BOX_UNREAD: str = "unread"


class PasteReturnedToBoxError(RuntimeError):
    pass


class PasteBoxBusyError(RuntimeError):
    pass


def classify_box(screen: Optional[str], body: str) -> str:
    if screen is None:
        return BOX_UNREAD
    view = input_box.scrolled_view(screen)
    if view is not None:
        return BOX_BODY if input_box.tail_of_body(view, body) else BOX_OTHER
    box = input_box.box_text(screen)
    if box is None:
        open_bottom = input_box.open_bottom_view(screen)
        if open_bottom is not None:
            return BOX_BODY if input_box.box_equals_body(open_bottom, body) else BOX_OTHER
        tail = input_box.clipped_tail(screen)
        if input_box.tail_of_body(tail, body):
            return BOX_BODY
        return BOX_OTHER if input_box.clipped_holds_body(tail, body) else BOX_UNREAD
    if box == "":
        return BOX_EMPTY
    return BOX_BODY if input_box.box_equals_body(box, body) else BOX_OTHER
