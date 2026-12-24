
from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

from fastapi import HTTPException

from src.api.error_response import api_error
from src.api.peer_auth import open_db
from src.core.db import DatastoreUnreadableError
from src.core.session_roles import archive_guard, check as session_roles_check


@dataclass(frozen=True)
class Screened:

    done: Optional[str] = None
    heirs: List[str] = field(default_factory=list)


def _read(session_uuid: str) -> Tuple[Optional[Tuple[int, str]], List[str]]:
    with closing(open_db()) as conn:
        return archive_guard.last_session(conn, session_uuid), archive_guard.heirs(conn, session_uuid)


async def screen(app_state: Any, session_uuid: str, choice: Optional[str]) -> Screened:
    if choice is not None and choice not in archive_guard.CHOICES:
        raise api_error(400, "invalid_request", field="lead_choice")
    try:
        only, heirs = await asyncio.to_thread(_read, session_uuid)
    except DatastoreUnreadableError as exc:
        raise api_error(503, "datastore_unavailable", exc, step="screen") from exc
    if only is None or choice == archive_guard.ARCHIVE_ANYWAY or not await archive_guard.holds_lead(app_state, session_uuid):
        return Screened(heirs=heirs)
    project_id, name = only
    if choice == archive_guard.SLEEP_INSTEAD:
        return Screened(done="Session kept as it is; its project's lead was not archived")
    if choice == archive_guard.ARCHIVE_PROJECT:
        from src.api.projects_routes import archive_project_for  # noqa: PLC0415

        await archive_project_for(project_id)
        await session_roles_check.after_change(app_state)
        return Screened(done=f"Project {name} archived with its sessions")
    raise HTTPException(status_code=409, detail={
        "code": archive_guard.CODE, "project": name, "project_id": project_id, "choices": list(archive_guard.CHOICES),
        "detail": f"this is the only session of {name} and it leads the project"})
