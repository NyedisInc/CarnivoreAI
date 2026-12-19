
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel

from src.models.activity_status import ActivityStatus


class LightPaint(BaseModel):
    """The status, its hint and its source swap into a browser's row together, so a held light never loses its hint.

    Fields: activity_status (one of the eight names); activity_hint (str | None); status_source (str | None).
    """

    activity_status: ActivityStatus
    activity_hint: Optional[str] = None
    status_source: Optional[str] = None
