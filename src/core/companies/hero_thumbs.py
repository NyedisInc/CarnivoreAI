
from __future__ import annotations

from pathlib import Path
from typing import Optional

import structlog

from src.core.companies import hero_images
from src.core.media.image_ops import render_thumbnail

logger = structlog.get_logger()

TIERS = {"thumb": 128, "card": 1400, "banner": 2400}
THUMB_MAX_PX = TIERS["thumb"]
THUMBS_DIR = "thumbs"
THUMB_EXT = "avif"
_THUMB_QUALITY = 80
_CLEANUP_EXTS = ("avif", "webp")


def _render(original: Path, max_px: int) -> bytes:
    data, _ext, _mime = render_thumbnail(original, max_px, quality=_THUMB_QUALITY)
    return data


def derive(original: Path, folder: Path, name: str, max_px: int, *, replaces: tuple[str, ...] = ()) -> Optional[Path]:
    try:
        stat = original.stat()
    except OSError:
        return None
    target = folder / f"{name}-{stat.st_mtime_ns}-{stat.st_size}.{THUMB_EXT}"
    if target.is_file():
        return target
    try:
        hero_images.atomic_write(target, _render(original, max_px))
    except (OSError, ValueError) as exc:
        logger.warning("hero_thumb_failed", name=name, path=str(original), error=str(exc))
        return None
    for pattern in (f"{name}-*", *replaces):
        for ext in _CLEANUP_EXTS:
            for stale in folder.glob(f"{pattern}.{ext}"):
                if stale != target:
                    stale.unlink(missing_ok=True)
    return target


def thumb_for(kind: str, row_id: int, original: Path, tier: str = "thumb") -> Optional[Path]:
    first_release = (f"{int(row_id)}-[0-9]*",) if tier == "thumb" else ()
    return derive(original, hero_images.images_dir(kind) / THUMBS_DIR, f"{int(row_id)}-{tier}", TIERS[tier],
                  replaces=first_release)
