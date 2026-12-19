
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional, Set, Tuple

AGENT_PREFIX, TRANSCRIPT_SUFFIX, META_SUFFIX = "agent-", ".jsonl", ".meta.json"


def folder_names(folder: Path) -> Optional[FrozenSet[str]]:
    try:
        return frozenset(os.listdir(folder))
    except FileNotFoundError:
        return frozenset()
    except OSError:
        return None


def agent_files_on_disk(parent: Path) -> Optional[FrozenSet[str]]:
    from src.core.subagents.reader import subagents_dir_for  # noqa: PLC0415

    names = folder_names(subagents_dir_for(parent))
    if names is None:
        return None
    return frozenset(n[len(AGENT_PREFIX):-len(TRANSCRIPT_SUFFIX)] for n in names if n.startswith(AGENT_PREFIX) and n.endswith(TRANSCRIPT_SUFFIX))


def workflow_agent_sizes(folder: Path) -> Tuple[Tuple[str, int], ...]:
    out = []
    try:
        runs = sorted(entry.path for entry in os.scandir(folder / "workflows") if entry.name.startswith("wf_"))
    except OSError:
        return ()
    for run in runs:
        try:
            with os.scandir(run) as entries:
                for entry in entries:
                    if entry.name.startswith(AGENT_PREFIX) and entry.name.endswith(TRANSCRIPT_SUFFIX) and entry.stat().st_size > 0:
                        out.append((entry.name[len(AGENT_PREFIX):-len(TRANSCRIPT_SUFFIX)], entry.stat().st_size))
        except OSError:
            continue
    return tuple(out)


META_PARENT = "parentAgentId"


def agent_facts(parent: Path, result: Any) -> Optional[Tuple[Dict[str, Optional[str]], FrozenSet[str]]]:
    from src.core.subagents.files import read_meta_facts  # noqa: PLC0415
    from src.core.subagents.reader import subagents_dir_for  # noqa: PLC0415

    folder = subagents_dir_for(parent)
    names = folder_names(folder)
    if names is None:
        return None
    calls: Dict[str, Optional[str]] = {}
    unparented: Set[str] = set()
    for row in result.subagents:
        if f"{AGENT_PREFIX}{row.id}{META_SUFFIX}" not in names and f"{AGENT_PREFIX}{row.id}{TRANSCRIPT_SUFFIX}" not in names:
            calls[row.id] = None
            continue
        meta = read_meta_facts(folder / f"{AGENT_PREFIX}{row.id}{META_SUFFIX}").fields
        call = (meta or {}).get("toolUseId")
        calls[row.id] = call if isinstance(call, str) else None
        if meta is not None and META_PARENT not in meta:
            unparented.add(row.id)
    return calls, frozenset(unparented)
