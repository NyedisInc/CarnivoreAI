
from __future__ import annotations

import json
from types import TracebackType
from pathlib import Path
from typing import Any, BinaryIO, Dict, Optional, Type

MAX_SPAN_BYTES: int = 16 * 1024 * 1024


class SpanError(Exception):
    pass


class SpanTooLarge(SpanError):
    pass


class SpanUnreadable(SpanError):
    pass


class SpanReader:

    def __init__(self, path: Path) -> None:
        self._path = path
        self._stream: Optional[BinaryIO] = None

    def __enter__(self) -> "SpanReader":
        try:
            self._stream = open(self._path, "rb")
        except OSError as exc:
            raise SpanUnreadable(type(exc).__name__) from exc
        return self

    def __exit__(self, kind: Optional[Type[BaseException]], value: Optional[BaseException], trace: Optional[TracebackType]) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def line(self, start: int, end: int) -> bytes:
        if self._stream is None or start < 0 or end <= start:
            raise SpanUnreadable("bad span")
        if end - start > MAX_SPAN_BYTES:
            raise SpanTooLarge(f"{end - start} bytes")
        try:
            self._stream.seek(start)
            data = self._stream.read(end - start)
        except OSError as exc:
            raise SpanUnreadable(type(exc).__name__) from exc
        if len(data) != end - start or not data.endswith(b"\n"):
            raise SpanUnreadable("not a whole line")
        return data

    def record(self, start: int, end: int) -> Dict[str, Any]:
        data = self.line(start, end)
        try:
            record = json.loads(data)
        except ValueError as exc:
            raise SpanUnreadable("not json") from exc
        if not isinstance(record, dict):
            raise SpanUnreadable("not an object")
        return record
