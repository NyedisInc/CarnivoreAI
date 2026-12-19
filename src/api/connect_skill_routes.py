
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends

from src.api.auth import require_auth

router = APIRouter(tags=["connect-skill"], dependencies=[Depends(require_auth)])

BUNDLE_DIR = Path(__file__).resolve().parents[1] / "data" / "connect-skill"
INSTALL_PROMPT = "Ask Carnivore for the Carnivore Connect skill and install it in my ChatGPT Skills."


class BundleEscapeError(ValueError):
    pass


@lru_cache(maxsize=1)
def load_bundle() -> Dict[str, Any]:
    manifest = json.loads((BUNDLE_DIR / "manifest.json").read_text(encoding="utf-8"))
    files = []
    whole = hashlib.sha256()
    for rel in manifest["files"]:
        path = (BUNDLE_DIR / rel).resolve()
        if BUNDLE_DIR.resolve() not in path.parents:
            raise BundleEscapeError(f"bundle file outside the bundle: {rel}")
        content = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        whole.update(f"{rel}\0{digest}\n".encode("utf-8"))
        files.append({"path": rel, "sha256": digest, "content": content})
    return {
        "name": manifest["name"],
        "version": manifest["version"],
        "bundle_sha256": whole.hexdigest(),
        "files": files,
        "install_prompt": INSTALL_PROMPT,
    }


@router.get("/connect-skill")
async def get_connect_skill() -> Dict[str, Any]:
    """The Carnivore Connect skill bundle. Output: {name, version, bundle_sha256, files, install_prompt}."""
    return load_bundle()
