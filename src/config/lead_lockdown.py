
from typing import Any

from pydantic import BaseModel

LEAD_LOCKDOWN_KEY = "lead_lockdown"


class LeadLockdownConfig(BaseModel):
    """The lockdown mode per rank: ``alpha`` (SysOp), ``company``, ``project`` and ``seat`` (a pinned Task Manager seat).

    Extra keys are ignored. Example: LeadLockdownConfig(project="enforce")
    """

    alpha: Any = "audit"
    company: Any = "audit"
    project: Any = "audit"
    seat: Any = "audit"
