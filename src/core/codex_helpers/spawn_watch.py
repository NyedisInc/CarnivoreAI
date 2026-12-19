
from __future__ import annotations

import contextlib
import threading
from typing import Callable, Iterator, Optional

_local = threading.local()


def notify(pid: int) -> None:
    sink: Optional[Callable[[int], None]] = getattr(_local, "sink", None)
    if sink is not None:
        sink(pid)


@contextlib.contextmanager
def watching(sink: Callable[[int], None]) -> Iterator[None]:
    before = getattr(_local, "sink", None)
    _local.sink = sink
    try:
        yield
    finally:
        _local.sink = before
