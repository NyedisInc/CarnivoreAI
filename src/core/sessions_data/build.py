
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from src.core.sessions_data import model as M
from src.plugins.sdk.session_data import BACKUP_BEHIND, BACKUP_NONE, SaveSessionData, SaveSessionFacts

SECONDS_PER_DAY = 86400.0
_OFFLOADED = "offloaded"


def parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def iso(moment: Optional[datetime]) -> Optional[str]:
    return moment.astimezone(timezone.utc).isoformat() if moment else None


def _epoch_iso(epoch: Optional[float]) -> Optional[str]:
    return iso(datetime.fromtimestamp(epoch, tz=timezone.utc)) if epoch and epoch > 0 else None


def _own_state(lifecycle: Optional[str], asleep: bool, closed: bool) -> str:
    if lifecycle == "running":
        return M.STATE_LIVE
    if asleep:
        return M.STATE_ASLEEP
    if closed or lifecycle == "stopped":
        return M.STATE_CLOSED
    return M.STATE_UNKNOWN


_ORIGIN_CREATOR = {"created": M.CREATOR_OWNER, "adopted": M.CREATOR_ADOPTED, "imported": M.CREATOR_IMPORTED, "observed": M.CREATOR_OBSERVED}


def _creator(uuid: str, agents: Optional[FrozenSet[str]], origin: Optional[str], swarm: bool, automated: bool) -> Optional[str]:
    if agents is not None and uuid in agents:
        return M.CREATOR_AGENT
    if swarm:
        return M.CREATOR_SWARM
    if automated:
        return M.CREATOR_AUTOMATION
    return _ORIGIN_CREATOR.get(origin or "")


def _row(uuid: str, title: Optional[str], state: str, archived: bool, created: Optional[datetime], last: Optional[datetime], facts: Optional[SaveSessionFacts],
         creator: Optional[str], now: datetime) -> M.SessionDataRow:
    idle = max(0.0, (now - last).total_seconds() / SECONDS_PER_DAY) if last else None
    return M.SessionDataRow(
        session_uuid=uuid, title=title, state=state, archived=archived, created_at=iso(created), last_active_at=iso(last),
        idle_days=None if idle is None else round(idle, 2), bytes_on_disk=facts.bytes_on_disk if facts else None, backup=facts.backup if facts else None,
        offload_state=facts.offload_state if facts else None, offloaded_at=_epoch_iso(facts.offloaded_at) if facts else None,
        hold_until=_epoch_iso(facts.hold_until) if facts else None, offloaded_bytes=facts.offloaded_bytes if facts else None, creator=creator,
        conversations=[M.ConversationSize(conversation_id=c, bytes=b, offloaded=o) for c, b, o in (facts.conversations if facts else ())])


def _is_history(facts: Optional[SaveSessionFacts]) -> bool:
    return facts is not None and facts.history_of is not None


def _from_record(rec: Any, facts: Optional[SaveSessionFacts], raw: Optional[Mapping[str, Any]], agents: Optional[FrozenSet[str]], now: datetime) -> M.SessionDataRow:
    state = _own_state(rec.lifecycle, bool(rec.asleep), bool(rec.closed))
    if (facts is not None and facts.offload_state == _OFFLOADED) or rec.offloaded is True:
        state = M.STATE_OFFLOADED
    last = max((t for t in (parse_time(rec.last_work_at), parse_time(rec.last_seen_running_at)) if t), default=None)
    creator = _creator(rec.session_uuid, agents, rec.origin, rec.swarm_agent_id is not None, (raw or {}).get("kind") == "automated")
    return _row(rec.session_uuid, rec.title, state, bool(rec.archived_at), parse_time(rec.created_at), last, facts, creator, now)


def _epoch_time(epoch: Optional[float]) -> Optional[datetime]:
    return datetime.fromtimestamp(epoch, tz=timezone.utc) if epoch is not None else None


def _from_facts(facts: SaveSessionFacts, raw: Optional[Mapping[str, Any]], agents: Optional[FrozenSet[str]], now: datetime) -> Tuple[M.SessionDataRow, Optional[int]]:
    raw = raw or {}
    creator = _creator(facts.session_uuid, agents, raw.get("origin"), raw.get("swarm_agent_id") is not None, raw.get("kind") == "automated")
    row = _row(facts.session_uuid, facts.title, M.STATE_OFFLOADED, bool(raw.get("archived_at")), _epoch_time(facts.created_epoch), _epoch_time(facts.last_active_epoch), facts, creator, now)
    return row, facts.project_id


def _group(rows: Sequence[Tuple[M.SessionDataRow, Optional[int]]], known: Mapping[int, str]) -> List[M.ProjectData]:
    groups: Dict[Optional[int], M.ProjectData] = {pid: M.ProjectData(project_id=pid, name=name, sessions=[]) for pid, name in known.items()}
    for row, pid in rows:
        key = pid if pid in known else None
        groups.setdefault(key, M.ProjectData(project_id=key, name=None, sessions=[])).sessions.append(row)
    ordered = sorted((g for pid, g in groups.items() if pid is not None), key=lambda g: (-len(g.sessions), (g.name or "").lower()))
    return ordered + ([groups[None]] if None in groups else [])


def _summary(projects: Sequence[M.ProjectData], save: Optional[SaveSessionData]) -> M.Summary:
    rows = [r for p in projects for r in p.sessions]
    distinct = {c.conversation_id: c for r in rows for c in r.conversations}.values()
    count = lambda state: sum(1 for r in rows if r.state == state)  # noqa: E731
    return M.Summary(
        sessions=len(rows), projects=len([p for p in projects if p.project_id is not None]), live=count(M.STATE_LIVE), asleep=count(M.STATE_ASLEEP), closed=count(M.STATE_CLOSED),
        offloaded=count(M.STATE_OFFLOADED), disk_bytes=sum(c.bytes for c in distinct if not c.offloaded) if save else None,
        offloaded_bytes=sum(c.bytes for c in distinct if c.offloaded) if save else None, vault_bytes=save.vault_bytes if save else None,
        backup_behind=sum(1 for r in rows if r.backup in (BACKUP_BEHIND, BACKUP_NONE)) if save else None)


def build(records: Sequence[Any], raw_rows: Mapping[str, Mapping[str, Any]], save: Optional[SaveSessionData], agents: Optional[FrozenSet[str]], projects: Mapping[int, str],
          now: datetime, save_reason: Optional[str] = None) -> M.SessionsDataAnswer:
    facts = save.sessions if save else {}
    names = {r.project_id: r.project_name for r in records if r.project_id is not None and r.project_name}
    names.update({f.project_id: f.project for f in facts.values() if f.project_id is not None and f.project})
    names.update(projects)
    placed: List[Tuple[M.SessionDataRow, Optional[int]]] = []
    seen = set()
    for rec in records:
        if rec.host_key not in (None, "local"):
            continue
        seen.add(rec.session_uuid)
        if _is_history(facts.get(rec.session_uuid)):
            continue
        placed.append((_from_record(rec, facts.get(rec.session_uuid), raw_rows.get(rec.session_uuid), agents, now), rec.project_id))
    placed.extend(_from_facts(f, raw_rows.get(uuid), agents, now) for uuid, f in facts.items() if uuid not in seen and f.offload_state == _OFFLOADED and not _is_history(f))
    groups = _group(placed, names)
    for g in groups:
        g.sessions.sort(key=lambda r: (r.idle_days is None, -(r.idle_days or 0.0), r.session_uuid))
    return M.SessionsDataAnswer(generated_at=iso(now) or "", save_available=save is not None, save_reason=save_reason, summary=_summary(groups, save), projects=groups)
