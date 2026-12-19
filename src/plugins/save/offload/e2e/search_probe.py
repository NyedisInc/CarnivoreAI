
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterator, List, Optional

from src.core.deepsearch import fallback_hook as fb
from src.plugins.save.offload.e2e import model as M
from src.plugins.save.vault.chunks import BlobStore
from src.plugins.save.vault.manifest import Manifest
from src.plugins.sdk.blob_codec import BlobCorrupt, BlobMissing, CodecUnavailable
from src.plugins.sdk.deepsearch_probe import SEARCH_TOKENS_MAX, ConversationIndex, ConversationsUnavailable, InvalidSearch, extract, rules as rules_mod, rules_for, service, tokens_of

SearchFn = Callable[[str, Optional[str]], Awaitable[Dict[str, Any]]]

USER_KIND = "user"
MIN_DISTINCT_WORDS = 5
CANDIDATES_MAX = 40
PROBE_SOURCE_ID = "e2e-probe-vault"


@dataclass(frozen=True)
class Probe:

    phrase: Optional[str]
    reason: str = ""


def _lines(blobs: BlobStore, manifest: Manifest) -> Iterator[bytes]:
    entry = manifest.main()
    if entry is None:
        return
    tail = b""
    for ref in entry.chunks:
        parts = (tail + blobs.get(ref)).split(b"\n")
        tail = parts.pop()
        yield from parts
    if tail:
        yield tail


def pick_phrase(blobs: BlobStore, manifest: Manifest, overrides: Dict[str, Any]) -> Probe:
    best: List[str] = []
    seen = 0
    try:
        for raw in _lines(blobs, manifest):
            found = extract(raw + b"\n", rules_for(overrides, manifest.family or "claude", "conversation"), manifest.family or "claude")
            if not found or found[0] != USER_KIND:
                continue
            words = tokens_of(found[1])
            if len(set(w.lower() for w in words)) < MIN_DISTINCT_WORDS:
                continue
            seen += 1
            if len(set(words)) > len(set(best)):
                best = words
            if seen >= CANDIDATES_MAX:
                break
    except (BlobMissing, BlobCorrupt, CodecUnavailable, OSError) as exc:
        return Probe(None, f"the vault copy cannot be read: {type(exc).__name__}")
    if not best:
        return Probe(None, f"no user line with {MIN_DISTINCT_WORDS}+ distinct words in the vault copy")
    return Probe(" ".join(best[:SEARCH_TOKENS_MAX]))


def index_search(state_dir: Path) -> SearchFn:
    index = ConversationIndex(state_dir)

    async def run(q: str, conversation_id: Optional[str]) -> Dict[str, Any]:
        return await service.search(index, q, kinds=[USER_KIND], conversation_id=conversation_id, limit=service.LIMIT_MAX,
                                    per_group=service.PER_GROUP_DEFAULT, scope=service.SCOPE_LOCAL)

    return run


def _verdict(answer: Dict[str, Any], cid: str) -> Optional[M.Line]:
    group = next((g for g in answer.get("groups") or [] if g.get("conversation_id") == cid), None)
    if group is None:
        return None
    hits = group.get("hits") or []
    if not hits:
        return M.line(cid, M.CHECK_SEARCH, M.FAIL, "found, but no hit could be opened (stale)")
    if not all(h.get("from_backup") is True for h in hits):
        return M.line(cid, M.CHECK_SEARCH, M.FAIL, "found, but a hit is not from_backup")
    return M.line(cid, M.CHECK_SEARCH, M.PASS, "")


async def probe(cid: str, phrase: Probe, search: SearchFn) -> M.Line:
    if phrase.phrase is None:
        return M.line(cid, M.CHECK_SEARCH, M.UNKNOWN, phrase.reason)
    try:
        found = _verdict(await search(phrase.phrase, None), cid)
        how = "found across all conversations"
        if found is None:
            found = _verdict(await search(phrase.phrase, cid), cid)
            how = "found only when asked by id (other conversations share the line)"
    except (ConversationsUnavailable, InvalidSearch) as exc:
        return M.line(cid, M.CHECK_SEARCH, M.UNKNOWN, f"the search index cannot be read: {exc}")
    if found is None:
        return M.line(cid, M.CHECK_SEARCH, M.FAIL, "the search did not return the conversation for its own user line")
    return found if found.status != M.PASS else M.line(cid, M.CHECK_SEARCH, M.PASS, how)


def read_overrides() -> Dict[str, Any]:
    return rules_mod.read_overrides()


@contextmanager
def vault_source(vault_root: Path) -> Iterator[None]:
    if fb.sources():
        yield
        return
    from src.plugins.save.fallback import BackupTranscripts  # noqa: PLC0415
    from src.plugins.save.vault.store import Vault  # noqa: PLC0415

    vault = Vault(vault_root)
    fb.register(PROBE_SOURCE_ID, BackupTranscripts(lambda: vault))
    try:
        yield
    finally:
        fb.unregister(PROBE_SOURCE_ID)
