
from __future__ import annotations

from typing import AbstractSet, Any, Dict, Mapping, NamedTuple, Optional, Set, Tuple

from src.core.timeline.shadow_agent_proofs import FIELD_END, pair_unjoined, pending_launch


class Aliases(NamedTuple):

    names: Mapping[str, Mapping[str, Any]]
    by_agent: Mapping[str, str]
    by_call: Mapping[str, str]
    launches: Mapping[str, Tuple[str, ...]]


def aliases_of(agents: Mapping[str, Mapping[str, Any]]) -> Aliases:
    by_agent: Dict[str, str] = {}
    by_call: Dict[str, str] = {}
    launches: Dict[str, Tuple[str, ...]] = {}
    for name, row in agents.items():
        agent = row.get("agent_id")
        if agent:
            launches[agent] = (*launches.get(agent, ()), name)
        if agent and (agent not in by_agent or row["start"] > agents[by_agent[agent]]["start"]):
            by_agent[agent] = name
        if row.get("tool_use_id"):
            by_call.setdefault(row["tool_use_id"], name)
    return Aliases(agents, by_agent, by_call, launches)


def launches_of(aliases: Aliases, name: str) -> Tuple[str, ...]:
    return aliases.launches.get(aliases.names[name].get("agent_id") or "", (name,))


def resolve(aliases: Aliases, key: str, tool_use_id: Optional[str]) -> Optional[str]:
    if key in aliases.names:
        return key
    if key in aliases.by_agent:
        return aliases.by_agent[key]
    for wanted in (key, tool_use_id):
        if wanted is not None and (wanted in aliases.names or wanted in aliases.by_call):
            return wanted if wanted in aliases.names else aliases.by_call[wanted]
    return None




def claimed_by(aliases: Aliases, excluded_ids: AbstractSet[str], calls: Mapping[str, Optional[str]]) -> Set[str]:
    claimed: Set[str] = set()
    for key in excluded_ids:
        name = resolve(aliases, key, calls.get(key))
        if name is not None:
            claimed.update(launches_of(aliases, name))
    return claimed


def timeline_only(timeline: Mapping[str, Mapping[str, Any]], claimed: AbstractSet[str]) -> Tuple[Dict[str, Dict[str, str]], int]:
    rows: Dict[str, Dict[str, str]] = {}
    pending = 0
    for name, row in timeline.items():
        if name in claimed:
            continue
        if pending_launch(row):
            pending += 1
        else:
            rows[name] = {FIELD_END: row[FIELD_END]}
    return rows, pending


def pairs_of(timeline: Mapping[str, Mapping[str, Any]], claimed: AbstractSet[str], unjoined: AbstractSet[str], started: Mapping[str, Any]) -> Dict[str, str]:
    threads = {name: row for name, row in timeline.items() if name not in claimed and not row.get("agent_id")}
    return pair_unjoined(threads, {key: started.get(key) for key in unjoined}) if threads and unjoined else {}
