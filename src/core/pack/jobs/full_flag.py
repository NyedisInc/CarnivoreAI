
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Set

import structlog

from src.config.errors import StateDirUnavailableError
from src.core.pack.jobs import boot, launch_line, policy as policy_mod, precheck, precheck_learn
from src.core.pack.jobs.precheck_hook import FLAG_PATTERNS, shape_lines
from src.core.pack.jobs.ssh import view as ssh_view
from src.core.pack.jobs.types import JobError, JobRequest
from src.core.pack.placement import workload
from src.core.safe_file_write import write_private_file

logger = structlog.get_logger()

NAME = "pack-jobs-full.flag"
_KINDS = (*workload.HEAVY_KINDS, workload.KIND_TEST_SMALL, workload.KIND_AGENT)
_RUNTIME_S = 3600.0


def path() -> Path:
    from src.config import settings  # noqa: PLC0415

    return Path(settings.get_state_dir()) / NAME


def _room_elsewhere(engine, project_uid: str, root: str, unread: List[Set[str]]) -> bool:
    project = {"uid": project_uid, "root": root}
    pol, view = policy_mod.get(engine.store, project_uid), precheck.checked_view(engine, project, far=False)
    unknown = any(names.isdisjoint(pol.never_use) for names in unread)
    for kind in _KINDS:
        agent = kind == workload.KIND_AGENT
        answer = precheck._placed(engine, project, pol, JobRequest(command="", folder=root, kind="suite" if agent else kind),  # noqa: SLF001
                                  agent=agent, est_runtime_s=_RUNTIME_S, view=view, setup=())
        if answer.decision == "remote" or (unknown and not agent and (answer.full_here or answer.decision == "refused")):
            return True
    return False


def content(engine) -> Optional[str]:
    roots: Dict[str, str] = launch_line.marked_roots(engine)
    if not roots:
        return None
    unread = ssh_view.unread(engine.store)
    if not any(_room_elsewhere(engine, uid, root, unread) for uid, root in roots.items()):
        return None
    learned = [line for shape in precheck_learn.heavy_shapes(engine.store, list(roots)) for line in shape_lines(shape)]
    return "\n".join(dict.fromkeys([*FLAG_PATTERNS, *learned])) + "\n"


class FullFlag:

    def __init__(self, target: Optional[Path] = None) -> None:
        self._target = target
        self._text: Optional[str] = None

    def clear(self) -> None:
        self._text = None
        try:
            (self._target or path()).unlink(missing_ok=True)
        except (OSError, StateDirUnavailableError) as exc:
            logger.warning("full_flag_not_removed", error_type=type(exc).__name__)

    def tick(self) -> None:
        try:
            text = content(boot.engine())
            if text is None:
                return self.clear()
            target = self._target or path()
            if text != self._text or not target.exists():
                write_private_file(target.parent, target.name, text.encode(), 0o600)
                self._text = text
        except JobError:
            self.clear()
        except Exception as exc:  # noqa: BLE001
            logger.warning("full_flag_failed", error_type=type(exc).__name__, error=str(exc))
            self.clear()
