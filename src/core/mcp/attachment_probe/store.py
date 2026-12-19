
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import time
from pathlib import Path
from typing import Iterator, Mapping, Optional

from src.config import settings
from src.plugins.sdk import signed_links

LINK_LABEL = "attachment-probe"
LINK_TTL_S = 600
LINK_PATH = "/api/v1/dev/attachment-probe/"
KEY_RE = re.compile(r"[0-9a-f]{32}")
_HOST_RE = re.compile(r"[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?")
_origin: contextvars.ContextVar[str] = contextvars.ContextVar("attachment_probe_origin", default="")


def root() -> Path:
    path = Path(settings.get_state_dir()) / "attachment-probe"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def part_path(key_hint: str) -> Path:
    return root() / f"{key_hint}.part"


def keep(part: Path, sha256: str) -> str:
    key = sha256[:32]
    final = root() / f"{key}.bin"
    os.chmod(part, 0o600)
    os.replace(part, final)
    return key


MAX_KEPT_BYTES = 2 * 1024 * 1024 * 1024


def has_room() -> bool:
    return sum(p.stat().st_size for p in root().iterdir() if p.is_file()) < MAX_KEPT_BYTES


def stored(key: str) -> Optional[Path]:
    if not KEY_RE.fullmatch(key or ""):
        return None
    path = root() / f"{key}.bin"
    return path if path.is_file() else None


def record(row: Mapping) -> None:
    path = root() / "results.jsonl"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": round(time.time(), 3), **row}, sort_keys=True) + "\n")


@contextlib.contextmanager
def using_origin(host: str, scheme: str) -> Iterator[None]:
    ok = _HOST_RE.fullmatch(host or "") and scheme in ("https", "http")
    token = _origin.set(f"{scheme}://{host}" if ok else "")
    try:
        yield
    finally:
        _origin.reset(token)


def link(key: str) -> str:
    origin = _origin.get()
    return f"{origin}{LINK_PATH}{signed_links.mint(LINK_LABEL, [key], LINK_TTL_S)}" if origin else ""


def key_for(ticket: str) -> Optional[str]:
    fields = signed_links.verify(LINK_LABEL, ticket, 1)
    return fields[0] if fields and KEY_RE.fullmatch(fields[0]) else None
