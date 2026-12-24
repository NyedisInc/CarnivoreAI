
import asyncio
import errno
import hashlib
import io
import os
import sqlite3
import subprocess
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import pytest

from src.core.pack.migrate import ops
from src.core.pack.migrate.ddl import apply_pack_migrate
from src.core.pack.transport import blobs, inbox_sweep, tarball
from src.core.pack.transport.ddl import apply_pack_transport

pytestmark = pytest.mark.skipif(subprocess.run(["which", "zstd"], capture_output=True).returncode != 0 and not os.path.exists("/opt/homebrew/bin/zstd"), reason="zstd missing")


def _archive(tmp_path, build) -> str:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        build(tar)
    path = tmp_path / "a.tar.zst"
    out = subprocess.run([tarball._zstd(), "-q", "-c"], input=raw.getvalue(), capture_output=True, check=True)
    path.write_bytes(out.stdout)
    return str(path)


def _file(tar, name, data=b"x"):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def _special(tar, name, kind, link=""):
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, link
    tar.addfile(info)


def _refused(tmp_path, build, **kw):
    dest = tmp_path / "dest"
    with pytest.raises(tarball.TarballError) as exc:
        tarball.extract_tarball(_archive(tmp_path, build), str(dest), **kw)
    assert exc.value.code == "unsafe_archive"
    assert not dest.exists()


def test_plain_archive_extracts(tmp_path):
    def build(tar):
        _file(tar, "src/a.txt", b"hello")
        _special(tar, "ok-link", tarfile.SYMTYPE, "src/a.txt")
    dest = tmp_path / "dest"
    assert tarball.extract_tarball(_archive(tmp_path, build), str(dest), max_bytes=1_000_000) == 2
    assert (dest / "src" / "a.txt").read_bytes() == b"hello"


@pytest.mark.parametrize("name", [".git/config", ".GIT/config", "sub/.git", "sub/.Git/hooks/post-merge", ".gitmodules", "./.gitmodules",
                                  ".git.", ".git ", ".GIT..", "sub/.git. .", ".gitmodules.", ".GitModules ", "./.gitmodules. "])
def test_git_control_paths_refused(tmp_path, name):
    _refused(tmp_path, lambda tar: _file(tar, name, b"[core]\n\tfsmonitor = touch /tmp/pwned\n"), max_bytes=1_000_000)


def test_symlink_out_of_root_refused(tmp_path):
    _refused(tmp_path, lambda tar: _special(tar, "evil", tarfile.SYMTYPE, "../../etc"), max_bytes=1_000_000)
    _refused(tmp_path, lambda tar: _special(tar, "evil", tarfile.SYMTYPE, "/etc"), max_bytes=1_000_000)


def test_hardlink_and_special_members_refused(tmp_path):
    def build(tar):
        _file(tar, "a", b"x")
        _special(tar, "b", tarfile.LNKTYPE, "a")
    _refused(tmp_path, build, max_bytes=1_000_000)
    _refused(tmp_path, lambda tar: _special(tar, "fifo", tarfile.FIFOTYPE), max_bytes=1_000_000)


def test_zstd_bomb_past_ceiling_refused(tmp_path):
    _refused(tmp_path, lambda tar: _file(tar, "big", b"\0" * 5_000_000), max_bytes=1_000_000)


def test_member_count_over_cap_refused(tmp_path):
    def build(tar):
        for i in range(6):
            _file(tar, f"f{i}", b"x")
    _refused(tmp_path, build, max_bytes=1_000_000, max_members=5)


def _put(inbox, blob_id, data, peer):
    return inbox.put(blob_id, 0, data, hashlib.sha256(data).hexdigest(), peer)


def test_inbox_quotas(tmp_path, monkeypatch):
    monkeypatch.setattr(blobs, "MAX_PEER_INBOX_BYTES", 10)
    monkeypatch.setattr(blobs, "MAX_TOTAL_INBOX_BYTES", 15)
    inbox = blobs.Inbox(tmp_path / "inbox")
    _put(inbox, "b-aaaaaaaaaaaa", b"12345678", "peerA")
    with pytest.raises(blobs.BlobError) as peer:
        _put(inbox, "b-bbbbbbbbbbbb", b"123", "peerA")
    assert (peer.value.code, peer.value.status) == ("inbox_quota_peer", 507)
    _put(inbox, "b-cccccccccccc", b"12345", "peerB")
    with pytest.raises(blobs.BlobError) as total:
        _put(inbox, "b-dddddddddddd", b"12345", "peerC")
    assert total.value.code == "inbox_quota_total"


SENDER, OTHER = "iid-sender-0001", "iid-other-00001"
DAY = 24 * 3600.0


@pytest.fixture()
def main_inbox(tmp_path, monkeypatch):
    db = tmp_path / "carnivore.db"
    with sqlite3.connect(db) as conn:
        apply_pack_transport(conn)
        apply_pack_migrate(conn)
    clock = {"awake": 1000.0}
    monkeypatch.setattr(inbox_sweep, "awake", lambda: clock["awake"])
    monkeypatch.setattr(inbox_sweep, "_LAST", {})
    monkeypatch.setattr(inbox_sweep, "_BACK", {})
    box = blobs.Inbox(tmp_path / "pack" / "inbox")

    def open_db():
        return sqlite3.connect(db, isolation_level=None)

    def send(blob_id, data=b"some bytes", peer=SENDER, *, age=0.0, seal=True):
        _put(box, blob_id, data, peer)
        if seal:
            box.seal(blob_id, len(data), hashlib.sha256(data).hexdigest(), "bundle")
        path = box.directory / f"{blob_id}.{'blob' if seal else 'part'}"
        os.utime(path, (time.time() - age,) * 2)
        with sqlite3.connect(db) as conn:
            blobs.ledger_note(conn, blob_id, peer, "in", "bundle", len(data), "sealed" if seal else "receiving")

    def sweep(peer=SENDER, later=120.0):
        clock["awake"] += later
        return sorted(inbox_sweep.sweep(box, peer, open_db))

    def rows():
        with sqlite3.connect(db) as conn:
            return sorted(r[0] for r in conn.execute("SELECT blob_id FROM pack_blobs"))

    return SimpleNamespace(box=box, send=send, sweep=sweep, rows=rows, open_db=open_db, clock=clock)


def _names(box):
    return sorted(p.name for p in box.directory.iterdir())


def test_an_empty_piece_is_refused_and_leaves_nothing(tmp_path):
    box = blobs.Inbox(tmp_path / "inbox")
    for _ in range(3):
        with pytest.raises(blobs.BlobError) as refused:
            _put(box, blobs.new_id(), b"", SENDER)
    assert (refused.value.code, refused.value.status) == ("empty_chunk", 422)
    assert "send the bytes" in refused.value.body()["detail"]["detail"]
    assert not box.directory.exists() or _names(box) == []


def test_one_computer_cannot_fill_the_inbox_with_small_files(tmp_path, monkeypatch):
    monkeypatch.setattr(blobs, "MAX_PEER_BLOBS", 3)
    box = blobs.Inbox(tmp_path / "inbox")
    for i in range(3):
        _put(box, f"b-small0000{i}", b"x", SENDER)
    with pytest.raises(blobs.BlobError) as refused:
        _put(blobs.Inbox(tmp_path / "inbox"), "b-small00009", b"x", SENDER)
    assert (refused.value.code, refused.value.status) == ("inbox_too_many_files", 507)
    assert _put(box, "b-other00001", b"x", OTHER) == 1
    assert box.put("b-small00001", 1, b"yz", hashlib.sha256(b"yz").hexdigest(), SENDER) == 3
    box.remove("b-small00000")
    assert _put(box, "b-small00009", b"x", SENDER) == 1


def test_a_nearly_full_disk_takes_no_more(tmp_path, monkeypatch):
    box = blobs.Inbox(tmp_path / "inbox")
    _put(box, "b-disk000001", b"abc", SENDER)
    more = hashlib.sha256(b"def").hexdigest()
    full = SimpleNamespace(free=tarball.FREE_MARGIN_BYTES + 2)
    with monkeypatch.context() as m:
        m.setattr(blobs.shutil, "disk_usage", lambda _p: full)
        with pytest.raises(blobs.BlobError) as refused:
            box.put("b-disk000001", 3, b"def", more, SENDER)
    assert (refused.value.code, refused.value.status) == ("inbox_disk_full", 507)
    real, calls = os.write, []

    def short(fd, data):
        calls.append(len(data))
        if len(calls) > 1:
            raise OSError(errno.ENOSPC, "full")
        return real(fd, bytes(data[:1]))

    with monkeypatch.context() as m:
        m.setattr(blobs.os, "write", short)
        with pytest.raises(blobs.BlobError) as refused:
            box.put("b-disk000001", 3, b"def", more, SENDER)
    assert refused.value.code == "inbox_disk_full" and box.status("b-disk000001")["received"] == 3
    assert box.put("b-disk000001", 3, b"def", more, SENDER) == 6
    assert box.seal("b-disk000001", 6, hashlib.sha256(b"abcdef").hexdigest(), "bundle").read_bytes() == b"abcdef"


def test_a_file_that_failed_its_check_leaves_no_owner_file(tmp_path):
    box = blobs.Inbox(tmp_path / "inbox")
    _put(box, "b-wrong00001", b"abc", SENDER)
    with pytest.raises(blobs.BlobError) as refused:
        box.seal("b-wrong00001", 3, "0" * 64, "bundle")
    assert refused.value.code == "hash_mismatch" and _names(box) == []


def test_the_sizes_are_kept_and_the_folder_is_not_read_for_every_piece(tmp_path, monkeypatch):
    box = blobs.Inbox(tmp_path / "inbox")
    reads = []
    real = blobs._Shelf.read
    monkeypatch.setattr(blobs._Shelf, "read", lambda shelf, directory: (reads.append(1), real(shelf, directory))[1])
    for i in range(20):
        blobs.Inbox(tmp_path / "inbox").put("b-long000001", i, b"x", hashlib.sha256(b"x").hexdigest(), SENDER)
    assert len(reads) == 1 and box.held()["b-long000001"].size == 20


def test_hashing_a_large_file_does_not_stop_other_senders(tmp_path, monkeypatch):
    box, other = blobs.Inbox(tmp_path / "inbox"), blobs.Inbox(tmp_path / "inbox")
    _put(box, "b-large00001", b"abc", SENDER)
    sums, real = [], blobs._file_sha256

    def slow(path):
        sums.append(path)
        sent = threading.Thread(target=_put, args=(other, "b-meanwhile1", b"x", OTHER))
        sent.start()
        sent.join(10)
        assert not sent.is_alive()
        return real(path)

    monkeypatch.setattr(blobs, "_file_sha256", slow)
    good = hashlib.sha256(b"abc").hexdigest()
    path = box.seal("b-large00001", 3, good, "bundle")
    assert box.seal("b-large00001", 3, good, "bundle") == path and len(sums) == 1
    with pytest.raises(blobs.BlobError) as refused:
        box.seal("b-large00001", 3, "0" * 64, "bundle")
    assert refused.value.code == "blob_sealed" and len(sums) == 1


def test_a_sealed_file_nobody_took_goes_with_its_row(main_inbox):
    m = main_inbox
    m.send("b-forgotten1", age=2 * DAY)
    m.send("b-half000001", age=2 * DAY, seal=False)
    m.send("b-growing001", age=60.0, seal=False, peer=OTHER)
    m.send("b-fresh00001", age=60.0, peer=OTHER)
    m.send("b-used000001", peer=OTHER)
    m.box.remove("b-used000001")
    (m.box.directory / "b-orphan0001.peer").write_text(SENDER)
    assert m.sweep() == ["b-half000001"]
    assert m.sweep(later=30.0) == []
    assert m.sweep(later=7200.0) == ["b-forgotten1"]
    assert _names(m.box) == ["b-fresh00001.blob", "b-fresh00001.peer", "b-growing001.part", "b-growing001.peer"]
    assert m.rows() == ["b-fresh00001", "b-growing001"]


def test_a_computer_that_slept_for_a_weekend_still_finds_its_files(main_inbox):
    m = main_inbox
    m.send("b-weekend001", age=3 * DAY)
    for _ in range(4):
        assert m.sweep(OTHER, later=7200.0) == []
    assert m.sweep(SENDER) == []
    assert m.box.sealed_path("b-weekend001", peer=SENDER).is_file()
    m.box.remove("b-weekend001")
    m.send("b-abandoned1", age=15 * DAY)
    assert m.sweep(OTHER) == ["b-abandoned1"]


def test_a_long_carry_keeps_its_first_file(main_inbox):
    m = main_inbox
    m.send("b-carry00001", age=2 * DAY)
    m.send("b-carry00002", age=600.0)
    assert m.sweep() == [] and m.sweep(later=7200.0) == []


@pytest.mark.parametrize("state, kept", [("applying", True), ("verifying", True), ("failed", False), ("flipped", False)])
def test_an_open_move_keeps_its_files(main_inbox, state, kept):
    m = main_inbox
    m.send("b-move000001", age=3 * DAY)
    with closing(m.open_db()) as conn:
        ops.create(conn, op_id="op-1", kind="project", role="target", subject_uid="uid-1", source_install_id=SENDER, target_install_id="me", state=state)
    m.sweep()
    assert m.sweep(later=7200.0) == ([] if kept else ["b-move000001"])


def test_a_ledger_that_cannot_be_read_drops_nothing(main_inbox):
    m = main_inbox
    m.send("b-unknown001", age=2 * DAY)
    m.sweep()
    m.clock["awake"] += 7200.0
    with pytest.raises(sqlite3.Error):
        inbox_sweep.sweep(m.box, SENDER, lambda: sqlite3.connect(":memory:"))
    assert m.box.sealed_path("b-unknown001", peer=SENDER).is_file()


def test_several_computers_send_and_resume_at_once(tmp_path):
    data = {f"iid-{n}": os.urandom(5000 + n) for n in range(4)}

    def send(peer, stop_after=None):
        box, count = blobs.Inbox(tmp_path / "inbox"), [0]

        async def request(method, path, *, content=None, headers=None, json=None):
            blob_id, _, tail = path.removeprefix(blobs.BLOB_PATH + "/").partition("?")
            try:
                if method == "GET":
                    return 200, box.status(blob_id, peer=peer)
                if method == "PUT":
                    count[0] += 1
                    if stop_after is not None and count[0] > stop_after:
                        raise ConnectionError("link lost")
                    return 200, {"received": box.put(blob_id, int(tail.removeprefix("offset=")), content, headers["X-Chunk-Sha256"], peer)}
                box.seal(blob_id.removesuffix("/seal"), json["size"], json["sha256"], json["kind"], peer=peer)
                return 200, {"sealed": True}
            except blobs.BlobError as exc:
                return exc.status, exc.body()

        source = tmp_path / f"{peer}.src"
        source.write_bytes(data[peer])
        return asyncio.run(blobs.send_file(request, str(source), blob_id=f"b-from-{peer}", kind="tar", chunk_bytes=700))

    with pytest.raises(ConnectionError):
        send("iid-0", stop_after=3)
    with ThreadPoolExecutor(4) as pool:
        ids = dict(zip(data, pool.map(send, data)))
    box = blobs.Inbox(tmp_path / "inbox")
    for peer, blob_id in ids.items():
        assert box.sealed_path(blob_id, peer=peer).read_bytes() == data[peer]


def test_the_blob_route_sweeps_first_and_never_fails_for_it(main_inbox, monkeypatch):
    from fastapi import HTTPException

    from src.api import federation_pack_transport_routes as routes

    m, sha = main_inbox, hashlib.sha256(b"new").hexdigest()
    m.send("b-old0000001", age=2 * DAY, seal=False)
    monkeypatch.setattr(routes.projects_service, "open_db_or_503", lambda _settings: m.open_db())
    assert routes._receive(m.box, "b-new0000001", 0, b"new", sha, SENDER, True) == 3
    assert m.box.status("b-old0000001") == {"received": 0, "sealed": False} and "b-old0000001" not in m.rows()

    def down(_settings):
        raise HTTPException(503, {"code": "db_unavailable"})

    monkeypatch.setattr(routes.projects_service, "open_db_or_503", down)
    m.clock["awake"] += 120.0
    assert routes._receive(m.box, "b-new0000002", 0, b"new", sha, SENDER, True) == 3
