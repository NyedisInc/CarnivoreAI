
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field

STATE_LIVE = "live"
STATE_ASLEEP = "asleep"
STATE_CLOSED = "closed"
STATE_OFFLOADED = "offloaded"
STATE_UNKNOWN = "unknown"
CREATOR_OWNER = "owner"
CREATOR_AGENT = "agent"
CREATOR_SWARM = "swarm"
CREATOR_AUTOMATION = "automation"
CREATOR_ADOPTED = "adopted"
CREATOR_IMPORTED = "imported"
CREATOR_OBSERVED = "observed"


class ConversationSize(BaseModel):
    """One conversation of a session's chain and its bytes, so totals can count each conversation once however many sessions hold it."""

    conversation_id: str
    bytes: int
    offloaded: bool = Field(description="true: its files are in the vault (offloaded); false: on disk")


class SessionDataRow(BaseModel):
    """One session. ``offload_state`` is the ledger's word only: whether a session could be offloaded NOW (eligible) needs the pid registry and the wake schedules, which this read does not take, so it is not claimed here (``GET /offload/candidates`` answers it)."""

    session_uuid: str
    title: Optional[str] = None
    state: str = Field(description="live | asleep | closed | offloaded | unknown (offloaded wins over the row's own state)")
    archived: bool = Field(False, description="the row was removed from the owner's lists (kept in the database)")
    created_at: Optional[str] = Field(None, description="UTC time the row was made; null when unknown")
    last_active_at: Optional[str] = Field(None, description="UTC time of its newest work or sighting running; null when unknown")
    idle_days: Optional[float] = Field(None, description="days since last_active_at; null when it is unknown")
    bytes_on_disk: Optional[int] = Field(None, description="its conversation files under Claude's folder (stat only); null when none or the save plugin is off")
    backup: Optional[str] = Field(None, description="covered | behind | none: whether the backup vault's newest point holds what is on disk (the offload's own test); null when not measured (save plugin off, or nothing on disk)")
    offload_state: Optional[str] = Field(None, description="offloading | offloaded | restoring | conflict | failed; null when never offloaded or not measured")
    offloaded_at: Optional[str] = Field(None, description="UTC time its conversation left Claude's folder")
    hold_until: Optional[str] = Field(None, description="UTC time the held copy may be purged (offloaded_at plus the hold); null once purged or when not offloaded")
    offloaded_bytes: Optional[int] = Field(None, description="bytes that moved out to the vault")
    conversations: List[ConversationSize] = Field(default_factory=list, description="the distinct conversations of its chain on disk or offloaded; a client sums bytes once per conversation id")
    creator: Optional[str] = Field(None, description="agent (the creator records) | swarm | automation | owner (created here) | adopted | imported | observed, from the session's origin; null when not known")


class ProjectData(BaseModel):
    """One project with its sessions (``project_id`` null: sessions filed under no project)."""

    project_id: Optional[int] = None
    name: Optional[str] = Field(None, description="null for the no-project group")
    sessions: List[SessionDataRow]


class Summary(BaseModel):
    """Totals over every session. The save-plugin figures are null while the plugin is off or its data could not be read."""

    sessions: int
    projects: int
    live: int
    asleep: int
    closed: int
    offloaded: int
    disk_bytes: Optional[int] = Field(None, description="bytes on disk, summed once per distinct conversation")
    offloaded_bytes: Optional[int] = Field(None, description="bytes offloaded to the vault, summed once per distinct conversation")
    vault_bytes: Optional[int] = Field(None, description="what the backup vault holds (its last assessment)")
    backup_behind: Optional[int] = Field(None, description="sessions whose backup is behind or none")


class SessionsDataAnswer(BaseModel):
    """``GET /sessions/data``."""

    generated_at: str
    save_available: bool = Field(description="false: the save plugin is off or its data was unreadable, so size, backup and offload columns are null")
    save_reason: Optional[str] = Field(None, description="why save_available is false, a code: save_off | sessions_unreadable | vault_unavailable | ledger_unreadable (the client words it)")
    summary: Summary
    projects: List[ProjectData]
