
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from src.core import session_change_notice
from src.core.claude_config.accounts_folder_cache import accounts_root
from src.core.provider_ledger import login_kind
from src.core.provider_setup.installers import INSTALLERS


async def open_install_session(manager: Any, app_state: Any, provider: str) -> Any:
    folder = accounts_root()
    await asyncio.to_thread(folder.mkdir, mode=0o700, parents=True, exist_ok=True)
    session = await manager.create_session(
        session_id=f"ses_{uuid.uuid4().hex[:8]}",
        working_dir=str(folder),
        auto_start_claude=False,
        project_name=f"install_{provider}",
        label=f"install {INSTALLERS[provider].label}",
    )
    await asyncio.to_thread(login_kind.stamp_login_session, manager, session.id)
    manager._sidecars.set_pending_install(session.id, provider)
    session_change_notice.publish(app_state, session_change_notice.build_structural_notice("created"))
    return session
