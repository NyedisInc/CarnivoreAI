
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import Any, Callable, Dict, List, Mapping, Optional

from src.core.hosts.ddl import LOCAL_HOST_KEY
from src.core.pack.load import process_summary, process_tree
from src.core.tmux_transport.run import tmux_argv_stdout
from src.core.tmux_discovery import TmuxVersionSkewError, tmux_argv_prefix

MAX_ROWS = 200
MAX_BYTES = 7 * 1024
DEFAULT_PROCS_PER_AGENT = 4
DEFAULT_OTHER_PROCS = 5
_SQL = ("SELECT s.id, s.session_uuid, s.tmux_socket, s.tmux_name, a.id, a.display_name FROM sessions s "
        "LEFT JOIN swarm_agents a ON a.session_row_id = s.id "
        "WHERE s.host_key = ? AND s.lifecycle = 'running' AND s.tmux_name IS NOT NULL")
_SQL_WITH_TITLES = (
    "SELECT s.id, s.session_uuid, s.tmux_socket, s.tmux_name, a.id, "
    "COALESCE(NULLIF(a.display_name, ''), NULLIF(s.title, ''), NULLIF(s.claude_title, ''), s.tmux_name) "
    "FROM sessions s LEFT JOIN swarm_agents a ON a.session_row_id = s.id "
    "WHERE s.host_key = ? AND s.lifecycle = 'running' AND s.tmux_name IS NOT NULL"
)


def pane_pids(sockets: List[str], *, run: Callable[[List[str]], Optional[str]] = tmux_argv_stdout) -> Dict[tuple, List[int]]:
    out: Dict[tuple, List[int]] = {}
    for socket in sockets:
        try:
            argv = tmux_argv_prefix(socket)
        except TmuxVersionSkewError:
            continue
        text = run(argv + ["list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}"])
        for line in (text or "").splitlines():
            name, _, pid = line.rpartition("\t")
            if name and pid.isdigit():
                out.setdefault((socket, name), []).append(int(pid))
    return out


def _top_procs(
    pids: List[int],
    by_pid: Dict[int, process_tree.Proc],
    commands: Mapping[int, str],
    limit: int,
    *,
    skip_idle_shells: bool = True,
) -> List[Dict[str, Any]]:
    if limit <= 0 or not pids:
        return []
    ranked: List[tuple] = []
    for pid in pids:
        proc = by_pid.get(pid)
        if proc is None:
            continue
        name, role = process_summary.summarize_process(commands.get(pid, ""))
        ranked.append((proc, name, role))
    if not ranked:
        return []
    ranked.sort(key=lambda item: (-item[0].cpu, -item[0].rss_kb, item[0].pid))
    if skip_idle_shells and len(ranked) > 1:
        non_idle_shell = [item for item in ranked if not (item[2] == "shell" and item[0].cpu < 0.2)]
        if non_idle_shell:
            ranked = non_idle_shell
    return [
        {
            "pid": proc.pid,
            "name": name,
            "role": role,
            "cpu_pct": round(proc.cpu, 1),
            "rss_mb": round(proc.rss_kb / 1024.0, 1),
        }
        for proc, name, role in ranked[:limit]
    ]


def summarise(
    rows: List[Dict[str, Any]],
    procs: List[process_tree.Proc],
    *,
    commands: Optional[Mapping[int, str]] = None,
    max_procs_per_agent: int = DEFAULT_PROCS_PER_AGENT,
    max_other_procs: int = DEFAULT_OTHER_PROCS,
    max_bytes: int = MAX_BYTES,
) -> Dict[str, Any]:
    out: List[Dict[str, Any]] = []
    counted: set = set()
    by_pid = {p.pid: p for p in procs}
    for row in rows:
        tree: set = set()
        for members in process_tree.trees(procs, row["pids"]).values():
            tree |= members
        if not tree:
            continue
        fresh = tree - counted
        counted |= tree
        entry: Dict[str, Any] = {
            "session_id": row["session_id"],
            "session_uuid": row["session_uuid"],
            "agent_id": row["agent_id"],
            "name": row["name"],
            "cpu_pct": round(sum(by_pid[p].cpu for p in tree), 1),
            "rss_mb": round(sum(by_pid[p].rss_kb for p in tree) / 1024.0, 1),
            "proc_count": len(tree),
            "_fresh": fresh,
        }
        if commands is not None:
            entry["procs"] = _top_procs(list(tree), by_pid, commands, max_procs_per_agent, skip_idle_shells=True)
        out.append(entry)
    out.sort(key=lambda r: -r["cpu_pct"])
    carn_cpu = sum(by_pid[p].cpu for p in counted)
    carn_rss = sum(by_pid[p].rss_kb for p in counted)
    other_pids = [p.pid for p in procs if p.pid not in counted]
    other_cpu = sum(by_pid[p].cpu for p in other_pids)
    other_rss = sum(by_pid[p].rss_kb for p in other_pids)
    other_procs: List[Dict[str, Any]] = []
    if commands is not None and max_other_procs > 0:
        active_other = [pid for pid in other_pids if by_pid[pid].cpu >= 0.5]
        pool = active_other if active_other else other_pids
        other_procs = _top_procs(pool, by_pid, commands, max_other_procs, skip_idle_shells=False)

    other_block: Dict[str, Any] = {
        "cpu_pct": round(other_cpu, 1),
        "rss_mb": round(other_rss / 1024.0, 1),
        "procs": other_procs,
    }
    overhead = len(json.dumps(other_block, separators=(",", ":"))) if commands is not None else 0
    row_budget = max(1024, max_bytes - overhead)

    kept: List[Dict[str, Any]] = []
    size = 0
    for idx, r in enumerate(out):
        r.pop("_fresh", None)
        if len(kept) >= MAX_ROWS:
            break
        encoded_len = len(json.dumps(r, separators=(",", ":"))) + 1
        if size + encoded_len > row_budget and "procs" in r:
            slim = {k: v for k, v in r.items() if k != "procs"}
            slim_len = len(json.dumps(slim, separators=(",", ":"))) + 1
            if size + slim_len <= row_budget:
                r = slim
                encoded_len = slim_len
            else:
                break
        elif size + encoded_len > row_budget:
            break
        size += encoded_len
        kept.append(r)

    result: Dict[str, Any] = {
        "rows": kept,
        "truncated": len(out) - len(kept),
        "count": len(out),
        "carnivore": {"cpu_pct": round(carn_cpu, 1), "rss_mb": round(carn_rss / 1024.0, 1), "agents": len(out)},
        "machine": {"cpu_pct": round(sum(p.cpu for p in procs), 1), "rss_mb": round(sum(p.rss_kb for p in procs) / 1024.0, 1)},
    }
    if commands is not None:
        result["other"] = other_block
    return result


def collect(
    open_db: Callable[[], sqlite3.Connection],
    *,
    ps: Callable[[], Optional[List[process_tree.Proc]]] = process_tree.read,
    run: Callable[[List[str]], Optional[str]] = tmux_argv_stdout,
    read_commands: Optional[Callable[[], Mapping[int, str]]] = process_summary.read_commands,
    max_procs_per_agent: int = DEFAULT_PROCS_PER_AGENT,
    max_other_procs: int = DEFAULT_OTHER_PROCS,
    max_bytes: int = MAX_BYTES,
) -> Optional[Dict[str, Any]]:
    with closing(open_db()) as conn:
        try:
            found = conn.execute(_SQL_WITH_TITLES, (LOCAL_HOST_KEY,)).fetchall()
        except sqlite3.OperationalError:
            found = conn.execute(_SQL, (LOCAL_HOST_KEY,)).fetchall()
    procs = ps()
    if procs is None:
        return None
    commands = read_commands() if read_commands is not None else None
    panes = pane_pids(sorted({str(r[2]) for r in found}), run=run)
    rows = [{"session_id": r[0], "session_uuid": r[1], "agent_id": r[4], "name": r[5] or r[3],
             "pids": panes.get((str(r[2]), str(r[3])), [])} for r in found]
    return summarise(
        [r for r in rows if r["pids"]],
        procs,
        commands=commands,
        max_procs_per_agent=max_procs_per_agent,
        max_other_procs=max_other_procs,
        max_bytes=max_bytes,
    )
