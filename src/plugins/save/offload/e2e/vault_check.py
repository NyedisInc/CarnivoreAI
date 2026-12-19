
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.plugins.save.offload import restore_check as rc
from src.plugins.save.offload.e2e import model as M
from src.plugins.save.vault import restore
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.manifest import Manifest, ManifestStore


@dataclass(frozen=True)
class VaultResult:

    line: M.Line
    manifest: Optional[Manifest]


def check_vault(row: Dict[str, Any], manifests: ManifestStore, blobs: BlobStore) -> VaultResult:
    cid = str(row.get("conversation_id", "?"))
    totals = rc.Totals()
    manifest = rc.check_conversation(row, manifests, blobs, totals)
    if totals.failures:
        reasons = [f"{f.kind} {f.rel}: {f.reason}".strip() for f in totals.failures]
        return VaultResult(M.line(cid, M.CHECK_VAULT, M.FAIL, M.first_reason(reasons) or ""), manifest)
    if manifest is None or not manifest.files:
        return VaultResult(M.line(cid, M.CHECK_VAULT, M.FAIL, "the pinned point holds no files"), manifest)
    reason = f"{len(manifest.files)} files, {manifest.raw_bytes()} bytes"
    if totals.notes:
        reason += f"; note: {M.first_reason([f'{n.rel}: {n.reason}' for n in totals.notes])}"
    return VaultResult(M.line(cid, M.CHECK_VAULT, M.PASS, reason), manifest)


def restore_sample(rows: Sequence[Dict[str, Any]], loaded: Dict[str, Manifest], blobs: BlobStore, scratch: Path,
                   count: int, seed: int) -> List[M.Line]:
    lines: List[M.Line] = []
    for row in rc.pick_sample([r for r in rows if r["conversation_id"] in loaded], count, seed):
        cid = str(row["conversation_id"])
        if (scratch / "restored" / cid).exists():
            lines.append(M.line(cid, M.CHECK_RESTORE, M.UNKNOWN, "scratch already holds a restore of this conversation from an earlier run; use a new scratch folder"))
            continue
        try:
            outcome = rc.compare_restored(blobs, loaded[cid], scratch / "restored" / cid)
        except (restore.RestoreError, OSError) as exc:
            lines.append(M.line(cid, M.CHECK_RESTORE, M.FAIL, f"restore failed: {exc}"))
            continue
        whole = outcome["written"] == outcome["files"] == outcome["same_as_vault"]
        reason = f"{outcome['same_as_vault']}/{outcome['files']} files match the vault"
        lines.append(M.line(cid, M.CHECK_RESTORE, M.PASS if whole else M.FAIL, reason))
    return lines
