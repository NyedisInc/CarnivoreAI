
from __future__ import annotations

from typing import Any, Optional

from src.core.provider_setup import terminal_state
from src.core.provider_setup.attempts import Attempt, ProviderAttempts


def _session_of(manager: Any, attempt: Attempt) -> Optional[str]:
    for session_id, session in list(manager._registry.sessions.items()):
        same_name = attempt.tmux is not None and getattr(session, "tmux_session", None) == attempt.tmux
        if session_id != attempt.session_id and not same_name:
            continue
        epoch = getattr(session, "tmux_created_epoch", None)
        if attempt.epoch and epoch and attempt.epoch != epoch:
            continue
        if terminal_state.is_live(manager, session_id):
            return session_id
    return None


def reattach(manager: Any, provider: str, attempts: ProviderAttempts) -> None:
    if not attempts.restored:
        return
    sidecars, missing = manager._sidecars, False
    for step in (attempts.install, attempts.sign_in):
        if step is None:
            continue
        found = _session_of(manager, step)
        if found is None:
            missing = True
            continue
        step.session_id = found
        if step is attempts.install:
            sidecars.install_sessions.setdefault(provider, found)
        elif step.account_id:
            sidecars.login_sessions.setdefault(step.account_id, found)
    attempts.restored = missing
