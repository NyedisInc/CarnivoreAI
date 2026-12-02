
from __future__ import annotations

import sys
from types import ModuleType
from typing import Optional


def backend_for(platform: Optional[str] = None) -> Optional[ModuleType]:
    name = platform or sys.platform
    if name == "darwin":
        from src.core.secret_store import macos
        return macos
    if name.startswith("linux"):
        from src.core.secret_store import libsecret
        return libsecret
    return None
