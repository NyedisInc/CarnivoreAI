from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache, partial
from pathlib import Path
from typing import BinaryIO, NamedTuple

Parser = Callable[[str, str], dict[str, int]]


class HistoryError(Exception):
    pass


class Channel(NamedTuple):

    requests: BinaryIO
    replies: BinaryIO

    def query(self, spec: bytes) -> tuple[bytes, int] | None:
        if b"\n" in spec or b"\r" in spec or b"\0" in spec:
            raise HistoryError("invalid path or revision in design history")
        self.requests.write(spec + b"\n")
        self.requests.flush()
        header = self.replies.readline()
        if header == spec + b" missing\n":
            return None
        fields = header.split()
        if len(fields) != 3 or fields[1] != b"blob" or not fields[2].isdigit() or not header.endswith(b"\n"):
            raise HistoryError(f"expected a Git blob for {spec!r}")
        return fields[0], int(fields[2])


def _contents(stream: Channel, oid: bytes, length: int) -> str:
    if stream.query(oid) != (oid, length):
        raise HistoryError("Git returned a different object for a known blob")
    data = stream.replies.read(length)
    if len(data) != length or stream.replies.read(1) != b"\n":
        raise HistoryError(f"incomplete Git blob {oid!r}")
    return data.decode().replace("\r\n", "\n").replace("\r", "\n")


class History:

    def __init__(self, root: Path, lookup: Channel, contents: Channel, parser: Parser) -> None:
        self.root = root
        self.lookup = lookup
        self.contents = lru_cache(maxsize=512)(partial(_contents, contents))
        self.parse = lru_cache(maxsize=512)(parser)

    def read(self, rev: str, path: str) -> str | None:
        key = self.lookup.query(f"{rev}:{path}".encode())
        return self.contents(*key) if key else None


_ACTIVE: ContextVar[History | None] = ContextVar("design_history", default=None)


def current(root: Path) -> History | None:
    reader = _ACTIVE.get()
    return reader if reader is not None and reader.root == root else None


@contextmanager
def _channel(root: Path, option: str) -> Iterator[Channel]:
    with subprocess.Popen(["git", "-C", str(root), "cat-file", option], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as git:
        assert git.stdin is not None and git.stdout is not None
        yield Channel(git.stdin, git.stdout)
    if git.returncode:
        raise HistoryError(f"git cat-file {option} stopped with exit {git.returncode}")


@contextmanager
def batch(root: Path, parser: Parser) -> Iterator[None]:
    try:
        with _channel(root, "--batch-check") as lookup, _channel(root, "--batch") as contents:
            token = _ACTIVE.set(History(root, lookup, contents, parser))
            try:
                yield
            finally:
                _ACTIVE.reset(token)
    except (OSError, UnicodeError) as exc:
        raise HistoryError(f"cannot read design history: {exc}") from exc


def read(root: Path, rev: str, path: str) -> str | None:
    history = current(root)
    if history is not None and rev not in ("", ":", "HEAD"):
        return history.read(rev, path)
    spec = f":{path}" if rev in ("", ":") else f"{rev}:{path}"
    proc = subprocess.run(["git", "-C", str(root), "show", spec], capture_output=True, text=True, check=False)
    return proc.stdout if proc.returncode == 0 else None
