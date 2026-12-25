
from __future__ import annotations

import gc
from typing import Tuple

import structlog

logger = structlog.get_logger()

GC_THRESHOLDS: Tuple[int, int, int] = (5000, 20, 50)


def set_running_thresholds() -> None:
    gc.set_threshold(*GC_THRESHOLDS)


def tune_after_startup() -> Tuple[int, int, int]:
    gc.collect()
    gc.freeze()
    set_running_thresholds()
    logger.info("gc_tuned", frozen=gc.get_freeze_count(), thresholds=list(GC_THRESHOLDS))
    return gc.get_threshold()
