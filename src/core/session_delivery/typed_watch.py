
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import Optional

MAX_WATCHED = 64

_REPORTS = re.compile(
    rb"(?:\x1b\[[IO]|\x1b\[<\d+;\d+;\d+[Mm]|\x1b\[M[\s\S]{3}|\x1b\[\??\d+;\d+R|\x1b\[[?>=][\d;]*c|\x1b\[\d+n|\x1b\[\?\d+;\d+\$y|\x1b\[\?\d+u"
    rb"|\x1b[\]P][^\x07\x1b]*(?:\x07|\x1b\\))+"
)


class TypedWatch:

    def __init__(self) -> None:
        self._typed: "OrderedDict[str, bool]" = OrderedDict()
        self._lock = threading.Lock()

    def watch(self, tmux_name: str) -> None:
        with self._lock:
            self._typed[tmux_name] = False
            while len(self._typed) > MAX_WATCHED:
                self._typed.popitem(last=False)

    def note(self, tmux_name: str, data: bytes) -> None:
        if tmux_name in self._typed and data and _REPORTS.fullmatch(data) is None:
            with self._lock:
                if tmux_name in self._typed:
                    self._typed[tmux_name] = True

    def renamed(self, old: str, new: str) -> None:
        with self._lock:
            if old in self._typed or new in self._typed:
                self._typed[old] = self._typed[new] = True
                while len(self._typed) > MAX_WATCHED:
                    self._typed.popitem(last=False)

    def typed(self, tmux_name: str) -> Optional[bool]:
        with self._lock:
            return self._typed.get(tmux_name)


TYPED = TypedWatch()
