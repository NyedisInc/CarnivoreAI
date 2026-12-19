
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict

from src.plugins.save.offload.e2e import model as M
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.manifest import Manifest, ManifestError, ManifestStore
from src.plugins.sdk.blob_codec import BlobCorrupt, BlobMissing, CodecUnavailable

DEFAULT_MIRROR = Path("/Volumes/Backup/manual-backups/carnivore-vault/vault")
UNREACHABLE = "mirror unreachable"


def reachable(mirror: Path) -> bool:
    return (mirror / "manifests").is_dir() and (mirror / "blobs").is_dir()


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _chunks_reason(vault: Path, mirror: Path, manifest: Manifest, deep: bool) -> str:
    mirror_blobs, vault_blobs = BlobStore(mirror), BlobStore(vault)
    done = set()
    for entry in manifest.files:
        for ref in entry.chunks:
            if ref.sha256 in done:
                continue
            done.add(ref.sha256)
            if deep:
                try:
                    mirror_blobs.get(ref)
                except BlobMissing:
                    return f"chunk {ref.sha256[:12]} of {entry.rel} is missing on the mirror"
                except (BlobCorrupt, CodecUnavailable):
                    return f"chunk {ref.sha256[:12]} of {entry.rel} is corrupt on the mirror"
                continue
            theirs, ours = mirror_blobs.find(ref.sha256), vault_blobs.find(ref.sha256)
            if theirs is None:
                return f"chunk {ref.sha256[:12]} of {entry.rel} is missing on the mirror"
            if ours is not None and theirs[0].stat().st_size != ours[0].stat().st_size:
                return f"chunk {ref.sha256[:12]} of {entry.rel} differs in size on the mirror"
    return ""


def check_mirror(row: Dict[str, Any], vault: Path, mirror: Path, deep: bool = True) -> M.Line:
    cid = str(row.get("conversation_id", "?"))
    if not reachable(mirror):
        return M.line(cid, M.CHECK_MIRROR, M.UNKNOWN, UNREACHABLE)
    unit, point = str(row.get("unit", "")), str(row.get("point_id", ""))
    theirs = ManifestStore(mirror).unit_dir(unit) / f"{point}.json"
    ours = ManifestStore(vault).unit_dir(unit) / f"{point}.json"
    try:
        if not theirs.is_file():
            return M.line(cid, M.CHECK_MIRROR, M.FAIL, "the mirror lacks the pinned point's manifest")
        if ours.is_file() and _digest(theirs) != _digest(ours):
            return M.line(cid, M.CHECK_MIRROR, M.FAIL, "the mirror's manifest of the pinned point differs from the vault's")
        manifest = ManifestStore(mirror).read(unit, point)
        reason = _chunks_reason(vault, mirror, manifest, deep)
    except ManifestError as exc:
        if not reachable(mirror):
            return M.line(cid, M.CHECK_MIRROR, M.UNKNOWN, UNREACHABLE)
        return M.line(cid, M.CHECK_MIRROR, M.FAIL, f"the mirror's manifest cannot be read: {exc}")
    except OSError as exc:
        return M.line(cid, M.CHECK_MIRROR, M.UNKNOWN, f"mirror read error: {exc.strerror or type(exc).__name__}")
    if reason:
        return M.line(cid, M.CHECK_MIRROR, M.FAIL, reason)
    mode = "every chunk decoded and hash-checked" if deep else "every chunk present at the vault's size"
    return M.line(cid, M.CHECK_MIRROR, M.PASS, f"{len(manifest.files)} files, {mode}")
