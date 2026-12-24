
from __future__ import annotations

import hashlib
import sys
from typing import BinaryIO, Iterator, Optional

_SPEC = b"version https://git-lfs.github.com/spec/"
_POINTER_MAX = 1024
_PACKET_MAX = 65516


def _read(stream: BinaryIO) -> Optional[bytes]:
    head = stream.read(4)
    if len(head) < 4:
        raise EOFError
    size = int(head, 16)
    return stream.read(size - 4) if size else None


def _until_flush(stream: BinaryIO) -> Iterator[bytes]:
    while (payload := _read(stream)) is not None:
        yield payload


def _write(stream: BinaryIO, *payloads: bytes) -> None:
    for payload in payloads:
        stream.write(b"%04x" % (len(payload) + 4) + payload)
    stream.write(b"0000")
    stream.flush()


def pointer(chunks: Iterator[bytes]) -> bytes:
    digest, size, head = hashlib.sha256(), 0, b""
    for chunk in chunks:
        digest.update(chunk)
        size += len(chunk)
        if len(head) < _POINTER_MAX:
            head += chunk[:_POINTER_MAX - len(head)]
    if not size or (size < _POINTER_MAX and head.startswith(_SPEC)):
        return head
    return b"version https://git-lfs.github.com/spec/v1\noid sha256:%s\nsize %d\n" % (digest.hexdigest().encode(), size)


def main(source: BinaryIO, sink: BinaryIO) -> None:
    list(_until_flush(source))
    _write(sink, b"git-filter-server\n", b"version=2\n")
    list(_until_flush(source))
    _write(sink, b"capability=clean\n")
    while True:
        try:
            list(_until_flush(source))
        except EOFError:
            return
        answer = pointer(_until_flush(source))
        _write(sink, b"status=success\n")
        _write(sink, *(answer[i:i + _PACKET_MAX] for i in range(0, len(answer), _PACKET_MAX)))
        _write(sink)


if __name__ == "__main__":
    main(sys.stdin.buffer, sys.stdout.buffer)
