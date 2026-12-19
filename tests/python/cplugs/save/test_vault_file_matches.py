
from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from typing import List, Tuple

from src.plugins.save.vault import constants as K
from src.plugins.save.vault import restore
from src.plugins.save.vault.manifest import FileEntry
from src.plugins.sdk.blob_codec import chain_sha
from tests.python.cplugs.save.vault_helpers import World, jsonl


def _recut(entry: FileEntry, body: bytes, cuts: List[int]) -> FileEntry:
    refs, at = [], 0
    for size in cuts:
        refs.append(replace(entry.chunks[0], sha256=hashlib.sha256(body[at:at + size]).hexdigest(), length=size))
        at += size
    return replace(entry, chunks=refs, sha256=chain_sha(refs), sha_kind=K.SHA_CHAIN)


def _odd_entry(tmp_path: Path) -> Tuple[Path, bytes, FileEntry]:
    world = World(tmp_path)
    body = jsonl(40)
    path = world.write_conversation(body)
    world.capture()
    entry = world.vault.manifests.newest(path.stem).main()  # type: ignore[union-attr]
    return path, body, _recut(entry, body, [100, 700, len(body) - 800])


def test_identical_bytes_match_however_the_copy_was_cut(tmp_path: Path) -> None:
    path, _body, entry = _odd_entry(tmp_path)
    assert restore.file_matches(path, entry)


def test_one_changed_byte_or_a_chunk_list_that_stops_short_never_matches(tmp_path: Path) -> None:
    path, body, entry = _odd_entry(tmp_path)
    for at in (50, 400, len(body) - 2):
        path.write_bytes(body[:at] + bytes([body[at] ^ 1]) + body[at + 1:])
        assert not restore.file_matches(path, entry), at
    path.write_bytes(body)
    assert not restore.file_matches(path, replace(entry, chunks=list(entry.chunks[:-1])))
