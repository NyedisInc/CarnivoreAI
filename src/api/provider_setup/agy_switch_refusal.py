
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

import structlog
from fastapi import HTTPException

from src.core.agy.accounts import AgyAccountError
from src.core.agy.login_swap import AgyRunning
from src.core.claude_resume_argv import list_process_table
from src.core.hosts.identity import is_remote_info

logger = structlog.get_logger()

_UNLOCK = "unlock it, or allow the request if your computer shows one, then try again"
SENTENCES: Dict[str, str] = {
    "processes_unreadable": "carnivore could not check whether antigravity is still open, and an open one would undo the switch. nothing was changed. try again in a moment",
    "no_copy": "carnivore has no saved login for this account. nothing was changed. sign in to it with add account",
    "copy_unreadable": f"the keychain did not let carnivore read a saved antigravity login. nothing was changed. {_UNLOCK}",
    "live_unreadable": f"the keychain did not let carnivore read the login antigravity has now. nothing was changed. {_UNLOCK}",
    "no_live_login": "carnivore cannot find the login antigravity uses in the keychain, so it cannot switch it. antigravity may be signed out, or keep its login in a file. nothing was changed. open antigravity, sign in, close it, then try again",
    "two_live_logins": "the keychain holds two antigravity logins and carnivore cannot tell which one antigravity uses. nothing was changed. in the keychain access app, search for gemini, remove the one that was not changed last, then try again",
    "live_not_saved": "the login antigravity has now is not saved, and switching would lose it. nothing was changed. add it first with add account, then switch",
    "live_other_account": "carnivore cannot be sure whose login antigravity has now, because another account was open in it, or none was seen. nothing was changed. choose add account, antigravity, which looks and saves that login, close antigravity, then switch",
    "may_not_hold": "antigravity was opened during the switch, or carnivore could not check that, so the switch may not have held. open antigravity and look which account it shows. if it is the old one, close it and switch again",
    "write_failed": f"the keychain did not take the login. {_UNLOCK}",
}


async def _who(request: Any, pids: List[int]) -> Tuple[List[str], List[int]]:
    manager = getattr(request.app.state, "session_manager", None)
    try:
        infos = await manager.list_session_infos() if manager is not None else []
    except (OSError, RuntimeError) as exc:
        logger.warning("agy_switch_sessions_unlisted", error=type(exc).__name__)
        infos = []
    panes = {info.session.pty_pid: info.label or info.tmux_session for info in infos if not is_remote_info(info) and info.session.pty_pid}
    parents = {row.pid: row.ppid for row in await asyncio.to_thread(list_process_table) or []}
    names, outside = set(), []
    for pid in pids:
        above, at = [pid], parents.get(pid)
        while at and at not in above:
            above.append(at)
            at = parents.get(at)
        name = next((panes[one] for one in above if one in panes), None)
        if name:
            names.add(name)
        elif not set(above[1:]) & set(pids):
            outside.append(pid)
    return sorted(names), outside


async def refusal(request: Any, exc: AgyAccountError) -> HTTPException:
    if not isinstance(exc, AgyRunning):
        return HTTPException(status_code=409, detail={"code": "agy_" + exc.code, "detail": SENTENCES.get(exc.code, SENTENCES["write_failed"])})
    names, outside = await _who(request, exc.pids)
    close = list(names)
    if outside:
        close.append(f"antigravity outside carnivore (process {', '.join(map(str, outside))})")
    return HTTPException(status_code=409, detail={
        "code": "agy_running", "sessions": names,
        "detail": f"an open antigravity session puts its own login back and would undo the switch. nothing was changed. close these first, then switch: {', '.join(close)}",
    })
