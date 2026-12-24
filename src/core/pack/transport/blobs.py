
from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import sqlite3
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

import structlog

from src.core.pack.transport import progress, tarball
from src.core.trail_entry import utc_now

logger = structlog.get_logger()

CHUNK_BYTES = 1024 * 1024
STALE_SECONDS = 24 * 3600.0
MAX_BLOB_BYTES = 8 * 1024 ** 3
MAX_PEER_INBOX_BYTES = 16 * 1024 ** 3
MAX_TOTAL_INBOX_BYTES = 32 * 1024 ** 3
MAX_PEER_BLOBS = 1000
KINDS = ("bundle", "tar", "transcripts", "memory", "manifest")
BLOB_PATH = "/federation/pack/blobs"
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
Request = Callable[..., Awaitable[Tuple[int, Any]]]

_SAYS = {
    "empty_chunk": "an empty piece was sent; send the bytes of the file",
    "inbox_too_many_files": "this computer already holds too many files from that computer; wait until they are used, then send again",
    "inbox_quota_peer": "this computer already holds as much from that computer as it takes; wait until it is used, then send again",
    "inbox_quota_total": "this computer's room for files from other computers is full; try again later",
    "inbox_disk_full": "this computer is low on disk space; free some space there, then send again",
}


class Held(NamedTuple):

    peer: str
    size: int
    written: float
    sealed: bool


class _Shelf:

    def __init__(self) -> None:
        self.lock, self.sealing = threading.RLock(), threading.Lock()
        self.files: Dict[str, Held] = {}
        self.bytes: Counter[str] = Counter()
        self.count: Counter[str] = Counter()
        self.orphans: Set[str] = set()
        self.hashed: Dict[str, Tuple[Tuple[int, int, int], str]] = {}
        self.counted = False

    def note(self, blob_id: str, held: Held) -> None:
        self.drop(blob_id, forget_hash=False)
        self.files[blob_id] = held
        self.bytes[held.peer] += held.size
        self.count[held.peer] += 1

    def drop(self, blob_id: str, *, forget_hash: bool = True) -> None:
        old = self.files.pop(blob_id, None)
        if old is not None:
            self.bytes[old.peer] -= old.size
            self.count[old.peer] -= 1
        if forget_hash:
            self.hashed.pop(blob_id, None)

    def read(self, directory: Path) -> None:
        found: Dict[str, Held] = {}
        owners: Set[str] = set()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    stem, suffix = os.path.splitext(entry.name)
                    if suffix == ".peer":
                        owners.add(stem)
                    if suffix not in (".part", ".blob"):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    twin = found.get(stem, Held("", 0, 0.0, False))
                    found[stem] = Held("", twin.size + st.st_size, max(twin.written, st.st_mtime), twin.sealed or suffix == ".blob")
        except FileNotFoundError:
            pass
        old, self.files = self.files, {}
        self.bytes.clear()
        self.count.clear()
        for blob_id, held in found.items():
            peer = (old[blob_id].peer if blob_id in old else "") or _read_owner(directory, blob_id) or ""
            self.note(blob_id, held._replace(peer=peer))
        self.hashed = {k: v for k, v in self.hashed.items() if k in found}
        self.orphans, self.counted = owners - set(found), True


_SHELVES_GUARD = threading.Lock()
_SHELVES: Dict[str, _Shelf] = {}


def _shelf_for(directory: Path) -> _Shelf:
    key = os.path.realpath(str(directory))
    with _SHELVES_GUARD:
        return _SHELVES.setdefault(key, _Shelf())


def _read_owner(directory: Path, blob_id: str) -> Optional[str]:
    try:
        return (directory / f"{blob_id}.peer").read_text()
    except OSError:
        return None


class BlobError(Exception):

    def __init__(self, code: str, status: int, received: Optional[int] = None) -> None:
        super().__init__(code)
        self.code, self.status, self.received = code, status, received

    def body(self) -> Dict[str, Any]:
        says = _SAYS.get(self.code)
        detail = {"code": self.code, **({"detail": says} if says else {})}
        return {"detail": detail, **({"received": self.received} if self.received is not None else {})}


def valid_id(blob_id: object) -> bool:
    return isinstance(blob_id, str) and bool(_ID_RE.match(blob_id))


def new_id() -> str:
    return "b-" + os.urandom(15).hex()


class Inbox:

    def __init__(self, directory: Path, *, clock: Callable[[], float] = time.time, max_blob_bytes: Optional[int] = None,
                 max_peer_bytes: Optional[int] = None, max_total_bytes: Optional[int] = None,
                 stale_seconds: Optional[float] = None, purge_sealed: bool = False) -> None:
        self.directory, self._clock = Path(directory), clock
        self._max_blob, self._max_peer, self._max_total = max_blob_bytes, max_peer_bytes, max_total_bytes
        self._stale, self._purge_sealed = stale_seconds, purge_sealed
        self._shelf = _shelf_for(self.directory)
        self._lock = self._shelf.lock

    def _part(self, blob_id: str) -> Path:
        return self.directory / f"{blob_id}.part"

    def _sealed(self, blob_id: str) -> Path:
        return self.directory / f"{blob_id}.blob"

    def _ensure(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.directory, 0o700)

    def _foreign(self, blob_id: str, peer: str) -> bool:
        if not (self._part(blob_id).is_file() or self._sealed(blob_id).is_file()):
            return False
        return not peer or self.owner(blob_id) != peer

    def status(self, blob_id: str, *, peer: str = "", strict_owner: bool = False) -> Dict[str, Any]:
        if not valid_id(blob_id):
            raise BlobError("bad_blob_id", 400)
        if strict_owner and self._foreign(blob_id, peer):
            raise BlobError("unknown_blob", 404)
        if self._sealed(blob_id).is_file():
            return {"received": self._sealed(blob_id).stat().st_size, "sealed": True}
        part = self._part(blob_id)
        return {"received": part.stat().st_size if part.is_file() else 0, "sealed": False}

    def _check_room(self, peer: str, have: int, more: int) -> None:
        shelf = self._shelf

        def over() -> Optional[str]:
            if not have and shelf.count[peer] >= MAX_PEER_BLOBS:
                return "inbox_too_many_files"
            if peer and shelf.bytes[peer] + more > (MAX_PEER_INBOX_BYTES if self._max_peer is None else self._max_peer):
                return "inbox_quota_peer"
            if sum(shelf.bytes.values()) + more > (MAX_TOTAL_INBOX_BYTES if self._max_total is None else self._max_total):
                return "inbox_quota_total"
            return None

        if not shelf.counted:
            shelf.read(self.directory)
        code = over()
        if code:
            shelf.read(self.directory)
            code = over()
        if code is None and shutil.disk_usage(self.directory).free - tarball.FREE_MARGIN_BYTES < more:
            code = "inbox_disk_full"
        if code:
            raise BlobError(code, 507)

    def _append(self, blob_id: str, have: int, data: bytes, peer: str) -> None:
        fd = os.open(self._part(blob_id), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            left = memoryview(data)
            while left:
                left = left[os.write(fd, left):]
            os.fsync(fd)
            self._shelf.note(blob_id, Held(peer, have + len(data), os.fstat(fd).st_mtime, False))
        except OSError as exc:
            os.ftruncate(fd, have)
            if not have:
                self.remove(blob_id)
            if exc.errno in (errno.ENOSPC, errno.EDQUOT):
                raise BlobError("inbox_disk_full", 507) from exc
            raise
        finally:
            os.close(fd)

    def put(self, blob_id: str, offset: int, data: bytes, chunk_sha256: str, peer: str = "", *, strict_owner: bool = False) -> int:
        if not valid_id(blob_id):
            raise BlobError("bad_blob_id", 400)
        if not data:
            raise BlobError("empty_chunk", 422)
        if len(data) > CHUNK_BYTES:
            raise BlobError("chunk_too_large", 413)
        if not _SHA_RE.match(chunk_sha256 or "") or hashlib.sha256(data).hexdigest() != chunk_sha256:
            raise BlobError("bad_chunk_hash", 422)
        with self._lock:
            if strict_owner and self._foreign(blob_id, peer):
                raise BlobError("blob_not_yours", 403)
            if self._sealed(blob_id).is_file():
                raise BlobError("blob_sealed", 409)
            self._ensure()
            part = self._part(blob_id)
            have = part.stat().st_size if part.is_file() else 0
            if offset != have:
                raise BlobError("offset_mismatch", 409, received=have)
            if have + len(data) > (MAX_BLOB_BYTES if self._max_blob is None else self._max_blob):
                raise BlobError("blob_too_large", 413)
            owner = (self.owner(blob_id) or "") if have else peer
            self._check_room(owner, have, len(data))
            if peer and not have:
                part.with_suffix(".peer").write_text(peer)
            self._append(blob_id, have, data, owner)
            return have + len(data)

    def seal(self, blob_id: str, size: int, sha256: str, kind: str, *, peer: str = "", strict_owner: bool = False) -> Path:
        if not valid_id(blob_id):
            raise BlobError("bad_blob_id", 400)
        if kind not in KINDS or not _SHA_RE.match(sha256 or ""):
            raise BlobError("bad_kind", 422)
        with self._shelf.sealing:
            with self._lock:
                if strict_owner and self._foreign(blob_id, peer):
                    raise BlobError("blob_not_yours", 403)
                done = self._sealed(blob_id).is_file()
                path = self._sealed(blob_id) if done else self._part(blob_id)
                before = _stamp(path)
                if before[0] != size:
                    raise BlobError("blob_sealed", 409) if done else BlobError("size_mismatch", 409, received=before[0])
                known = self._shelf.hashed.get(blob_id)
            try:
                digest = known[1] if known and known[0] == before else _file_sha256(path)
            except FileNotFoundError as exc:
                raise BlobError("unknown_blob", 404) from exc
            with self._lock:
                now = _stamp(path)
                if now != before:
                    raise BlobError("size_mismatch", 409, received=now[0])
                if done:
                    self._shelf.hashed[blob_id] = (now, digest)
                    if digest == sha256:
                        return path
                    raise BlobError("blob_sealed", 409)
                if digest != sha256:
                    self.remove(blob_id)
                    raise BlobError("hash_mismatch", 422)
                sealed = self._sealed(blob_id)
                os.replace(path, sealed)
                os.chmod(sealed, 0o600)
                self._shelf.note(blob_id, Held(self.owner(blob_id) or "", size, sealed.stat().st_mtime, True))
                self._shelf.hashed[blob_id] = (now, digest)
                return sealed

    def sealed_path(self, blob_id: str, *, peer: str) -> Path:
        if not valid_id(blob_id):
            raise BlobError("bad_blob_id", 400)
        path = self._sealed(blob_id)
        if not path.is_file():
            raise BlobError("unknown_blob", 404)
        if not peer or self.owner(blob_id) != peer:
            logger.warning("pack_blob_owner_mismatch", blob_id=blob_id, requested_by=peer or None)
            raise BlobError("blob_not_yours", 403)
        return path

    def owner(self, blob_id: str) -> Optional[str]:
        if not valid_id(blob_id):
            return None
        return _read_owner(self.directory, blob_id)

    def remove(self, blob_id: str) -> None:
        if valid_id(blob_id):
            with self._lock:
                self._part(blob_id).unlink(missing_ok=True)
                self._sealed(blob_id).unlink(missing_ok=True)
                self._part(blob_id).with_suffix(".peer").unlink(missing_ok=True)
                self._shelf.drop(blob_id)

    def held(self) -> Dict[str, Held]:
        with self._lock:
            self._shelf.read(self.directory)
            return dict(self._shelf.files)

    def purge_stale(self, waited_for: Optional[Callable[[str, Held], bool]] = None) -> List[str]:
        gone: List[str] = []
        limit = STALE_SECONDS if self._stale is None else self._stale
        with self._lock:
            for blob_id, held in self.held().items():
                if self._clock() - held.written <= limit:
                    continue
                if held.sealed and not self._purge_sealed and (waited_for is None or waited_for(blob_id, held)):
                    continue
                self.remove(blob_id)
                gone.append(blob_id)
            for blob_id in self._shelf.orphans:
                (self.directory / f"{blob_id}.peer").unlink(missing_ok=True)
        return gone


def _stamp(path: Path) -> Tuple[int, int, int]:
    try:
        st = path.stat()
    except FileNotFoundError as exc:
        raise BlobError("unknown_blob", 404) from exc
    return st.st_size, st.st_mtime_ns, st.st_ino


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def file_sha256(path: str) -> str:
    return _file_sha256(Path(path))


async def send_file(request: Request, path: str, *, blob_id: str, kind: str, chunk_bytes: int = CHUNK_BYTES,
                    base_path: str = BLOB_PATH) -> str:
    if kind not in KINDS or not valid_id(blob_id):
        raise BlobError("bad_blob", 400)
    size, digest = os.path.getsize(path), file_sha256(path)
    base = f"{base_path}/{blob_id}"
    status, answer = await request("GET", base)
    offset = int(answer.get("received", 0)) if status == 200 and isinstance(answer, dict) else 0
    if status == 200 and isinstance(answer, dict) and answer.get("sealed"):
        return blob_id
    progress.blob_start(kind, size, offset)
    with open(path, "rb") as handle:
        while offset < size:
            handle.seek(offset)
            data = handle.read(min(chunk_bytes, size - offset))
            status, answer = await request("PUT", f"{base}?offset={offset}", content=data,
                                           headers={"X-Chunk-Sha256": hashlib.sha256(data).hexdigest()})
            if status == 200:
                offset += len(data)
                progress.blob_bytes(len(data))
            elif status == 409 and isinstance(answer, dict) and isinstance(answer.get("received"), int):
                offset = answer["received"]
            else:
                raise BlobError(_code(answer, "send_failed"), status)
    status, answer = await request("POST", f"{base}/seal", json={"size": size, "sha256": digest, "kind": kind})
    if status != 200:
        raise BlobError(_code(answer, "send_failed"), status)
    progress.blob_sealed(kind, size)
    return blob_id


def _code(answer: Any, default: str) -> str:
    detail = answer.get("detail") if isinstance(answer, dict) else None
    code = detail.get("code") if isinstance(detail, dict) else None
    return code if isinstance(code, str) else default


def ledger_note(conn: sqlite3.Connection, blob_id: str, peer_install_id: str, direction: str, kind: Optional[str], size: int,
                state: str, *, sha256: Optional[str] = None, path: Optional[str] = None) -> None:
    conn.execute(
        "INSERT INTO pack_blobs (blob_id, peer_install_id, direction, kind, size, sha256, state, path, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(blob_id) DO UPDATE SET kind = COALESCE(excluded.kind, kind), "
        "size = excluded.size, sha256 = COALESCE(excluded.sha256, sha256), state = excluded.state, path = COALESCE(excluded.path, path)",
        (blob_id, peer_install_id, direction, kind, size, sha256, state, path, utc_now()))


def request_via(client: Any, timeout: float = 60.0) -> Request:
    import asyncio

    async def request(method: str, path: str, *, content: Optional[bytes] = None, headers: Optional[Dict[str, str]] = None,
                      json: Any = None) -> Tuple[int, Any]:
        reply = await asyncio.wait_for(
            client.request(method, path, json=json, content=content, headers=headers, timeout=timeout), timeout + 5.0)
        try:
            return reply.status_code, reply.json()
        except ValueError:
            return reply.status_code, None

    return request
