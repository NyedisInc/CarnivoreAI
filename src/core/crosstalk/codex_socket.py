
from __future__ import annotations

import hashlib
import os
from pathlib import Path


class SocketNameError(ValueError):
    pass


def socket_path(session_id: str) -> Path:
    if not session_id or len(session_id) > 256:
        raise SocketNameError("invalid session id for Codex socket")
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:24]
    return Path("/tmp") / f"carnivore-codex-{os.getuid()}" / f"{digest}.sock"
