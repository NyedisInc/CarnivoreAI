
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Tuple

_RAW: Dict[str, Tuple[Optional[str], Optional[str]]] = {}


def remember(infos: Iterable[Any]) -> None:
    _RAW.clear()
    for info in infos:
        session = getattr(info, "session", None)
        if session is not None:
            status = info.activity_status
            _RAW[session.id] = (getattr(status, "value", status), info.status_source)


def raw_for(session_id: str) -> Optional[Tuple[Optional[str], Optional[str]]]:
    return _RAW.get(session_id)
