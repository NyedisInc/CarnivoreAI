from __future__ import annotations

from pathlib import Path

import structlog

from src.core.web_bundle import inputs

logger = structlog.get_logger()


def warn_if_old(root: Path) -> bool:
    if inputs.state(root) != inputs.STALE:
        return False
    logger.warning("front_end_older_than_its_sources", serving=str(root / inputs.DIST), build_it_with=inputs.HOW_TO_BUILD)
    return True
