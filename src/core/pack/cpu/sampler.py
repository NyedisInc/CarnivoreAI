
from __future__ import annotations

import sqlite3
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Tuple

from src.core.machine_stats.sample import MachineSampler
from src.core.pack.load import agents as agents_mod

MAX_HISTORY = 60
HISTORY_MIN_INTERVAL_S = 2.0
LOCAL_MAX_PROCS_PER_AGENT = 12
LOCAL_MAX_OTHER_PROCS = 10
LOCAL_MAX_BYTES = 128 * 1024
HISTORY_TOP_AGENTS = 8


def _opt_float(val: Any, digits: int = 1) -> Optional[float]:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return round(float(val), digits)
    return None


def _opt_int(val: Any) -> Optional[int]:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return int(val)
    return None


def _clean_procs(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        pid = _opt_int(item.get("pid"))
        name = str(item.get("name") or "process")[:28]
        role = str(item.get("role") or "tool")[:16]
        cpu_pct = _opt_float(item.get("cpu_pct"), 1)
        rss_mb = _opt_float(item.get("rss_mb"), 1)
        if pid is None or cpu_pct is None:
            continue
        out.append({
            "pid": pid,
            "name": name,
            "role": role,
            "cpu_pct": cpu_pct,
            "rss_mb": rss_mb if rss_mb is not None else 0.0,
        })
    return out


def _clean_agent_rows(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, Mapping):
            continue
        session_id = _opt_int(row.get("session_id"))
        session_uuid = str(row.get("session_uuid") or "")
        name = str(row.get("name") or session_uuid or f"session-{session_id or 0}")[:80]
        cpu_pct = _opt_float(row.get("cpu_pct"), 1)
        rss_mb = _opt_float(row.get("rss_mb"), 1)
        if cpu_pct is None:
            continue
        procs = _clean_procs(row.get("procs"))
        proc_count = _opt_int(row.get("proc_count"))
        out.append({
            "key": session_uuid or (f"s:{session_id}" if session_id is not None else name),
            "session_id": session_id,
            "session_uuid": session_uuid or None,
            "agent_id": _opt_int(row.get("agent_id")),
            "name": name,
            "cpu_pct": cpu_pct,
            "rss_mb": rss_mb if rss_mb is not None else 0.0,
            "proc_count": proc_count if proc_count is not None else len(procs),
            "procs": procs,
        })
    out.sort(key=lambda item: (-item["cpu_pct"], -item["rss_mb"], item["name"].lower()))
    return out


def _build_machine_entry(
    *,
    install_id: str,
    label: str,
    is_self: bool,
    is_master: bool,
    state: str,
    live: bool,
    age_seconds: Optional[int],
    load: Mapping[str, Any],
    pressure: Mapping[str, Any],
    agents_section: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    cores = _opt_int(load.get("cores") or load.get("cpu_count"))
    cpu_percent = _opt_float(load.get("cpu_percent"), 1)
    load_1 = _opt_float(load.get("load_1"), 2)
    memory_percent = _opt_float(load.get("memory_percent"), 1)
    pressure_pegged = bool(pressure.get("pegged")) if isinstance(pressure, Mapping) else False

    agents_list = _clean_agent_rows(agents_section.get("rows")) if isinstance(agents_section, Mapping) else []
    carn = agents_section.get("carnivore") if isinstance(agents_section, Mapping) else None
    mach = agents_section.get("machine") if isinstance(agents_section, Mapping) else None
    other = agents_section.get("other") if isinstance(agents_section, Mapping) else None

    carn_cpu = _opt_float(carn.get("cpu_pct"), 1) if isinstance(carn, Mapping) else None
    carn_rss = _opt_float(carn.get("rss_mb"), 1) if isinstance(carn, Mapping) else None
    agent_count = _opt_int(carn.get("agents")) if isinstance(carn, Mapping) else len(agents_list)
    mach_cpu = _opt_float(mach.get("cpu_pct"), 1) if isinstance(mach, Mapping) else None
    other_procs = _clean_procs(other.get("procs")) if isinstance(other, Mapping) else []
    other_cpu = _opt_float(other.get("cpu_pct"), 1) if isinstance(other, Mapping) else None
    other_rss = _opt_float(other.get("rss_mb"), 1) if isinstance(other, Mapping) else None

    if other_cpu is None and mach_cpu is not None and carn_cpu is not None:
        other_cpu = round(max(0.0, mach_cpu - carn_cpu), 1)
    if cpu_percent is None and mach_cpu is not None and cores and cores > 0:
        cpu_percent = round(min(100.0, mach_cpu / cores), 1)
    busy_cores = round(mach_cpu / 100.0, 2) if mach_cpu is not None else (
        round(cpu_percent * cores / 100.0, 2) if (cpu_percent is not None and cores) else None
    )

    return {
        "install_id": install_id,
        "label": label or install_id,
        "is_self": is_self,
        "is_master": is_master,
        "state": state,
        "live": live,
        "age_seconds": age_seconds,
        "cores": cores,
        "cpu_percent": cpu_percent,
        "busy_cores": busy_cores,
        "load_1": load_1,
        "memory_percent": memory_percent,
        "pressure_pegged": pressure_pegged,
        "carnivore_cpu_pct": carn_cpu if carn_cpu is not None else 0.0,
        "carnivore_rss_mb": carn_rss if carn_rss is not None else 0.0,
        "other_cpu_pct": other_cpu if other_cpu is not None else 0.0,
        "other_rss_mb": other_rss if other_rss is not None else 0.0,
        "agent_count": agent_count if agent_count is not None else len(agents_list),
        "agents": agents_list,
        "other_procs": other_procs,
        "truncated_agents": _opt_int(agents_section.get("truncated")) if isinstance(agents_section, Mapping) else 0,
    }


def signature(payload: Mapping[str, Any]) -> Any:
    machines = payload.get("machines") or []
    parts: List[Tuple[Any, ...]] = []
    for m in machines:
        agents_sig = tuple(
            (
                a.get("key"),
                int(round((a.get("cpu_pct") or 0.0) / 5.0)),
                (a.get("procs") or [{}])[0].get("name") if a.get("procs") else None,
            )
            for a in (m.get("agents") or [])[:8]
        )
        parts.append((
            m.get("install_id"),
            m.get("state"),
            int(round((m.get("cpu_percent") or 0.0) / 2.0)) if m.get("cpu_percent") is not None else None,
            int(round((m.get("carnivore_cpu_pct") or 0.0) / 5.0)),
            agents_sig,
        ))
    return tuple(parts)


class PackCpuSampler:

    def __init__(
        self,
        open_db: Callable[[], sqlite3.Connection],
        *,
        machine_sampler: Optional[MachineSampler] = None,
        wiring_getter: Optional[Callable[[], Any]] = None,
        local_agents: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
        clock: Callable[[], float] = time.time,
        mono: Callable[[], float] = time.monotonic,
    ) -> None:
        self._open_db = open_db
        self._machine_sampler = machine_sampler
        self._wiring_getter = wiring_getter
        self._local_agents = local_agents
        self._clock = clock
        self._mono = mono
        self._lock = threading.Lock()
        self._machine_history: Dict[str, Deque[Dict[str, Any]]] = {}
        self._pack_history: Deque[Dict[str, Any]] = deque(maxlen=MAX_HISTORY)
        self._last_history_at: float = -1e9
        self._last_payload: Optional[Dict[str, Any]] = None
        self._last_sampled_at: float = -1e9

    def _collect_local_agents(self) -> Optional[Dict[str, Any]]:
        if self._local_agents is not None:
            return self._local_agents()
        return agents_mod.collect(
            self._open_db,
            max_procs_per_agent=LOCAL_MAX_PROCS_PER_AGENT,
            max_other_procs=LOCAL_MAX_OTHER_PROCS,
            max_bytes=LOCAL_MAX_BYTES,
        )

    def _collect_machines_raw(self) -> List[Dict[str, Any]]:
        local_agents = self._collect_local_agents()
        local_load: Dict[str, Any] = {}
        if self._machine_sampler is not None:
            try:
                reading = self._machine_sampler.read(2.0)
                if isinstance(reading, Mapping):
                    local_load = dict(reading)
            except Exception:  # noqa: BLE001
                local_load = {}

        wired = self._wiring_getter() if self._wiring_getter is not None else None
        if wired is not None:
            try:
                peers = wired.peers()
                view = wired.runtime.view(peers)
                raw_machines = view.get("machines") if isinstance(view, Mapping) else None
            except Exception:  # noqa: BLE001
                raw_machines = None
        else:
            raw_machines = None

        entries: List[Dict[str, Any]] = []
        if isinstance(raw_machines, list) and raw_machines:
            for item in raw_machines:
                if not isinstance(item, Mapping):
                    continue
                is_self = bool(item.get("is_self"))
                snap = item.get("snapshot") if isinstance(item.get("snapshot"), Mapping) else None
                load = dict(snap.get("load") or {}) if snap else {}
                if is_self and local_load:
                    for k in ("cpu_percent", "cpu_count", "memory_percent", "load_1"):
                        if local_load.get(k) is not None and load.get(k) is None:
                            load[k] = local_load[k]
                        elif is_self and k == "cpu_percent" and local_load.get(k) is not None:
                            load[k] = local_load[k]
                pressure = snap.get("pressure") if (snap and isinstance(snap.get("pressure"), Mapping)) else {}
                agents_section = local_agents if is_self else (snap.get("agents") if snap else None)
                state = str(item.get("state") or ("self" if is_self else "unknown"))
                live = is_self or (state == "connected" and snap is not None)
                entries.append(
                    _build_machine_entry(
                        install_id=str(item.get("install_id") or ("local" if is_self else "unknown")),
                        label=str(item.get("label") or ("this computer" if is_self else "")),
                        is_self=is_self,
                        is_master=bool(item.get("is_master")),
                        state=state,
                        live=live,
                        age_seconds=_opt_int(item.get("age_seconds")),
                        load=load,
                        pressure=pressure,
                        agents_section=agents_section,
                    )
                )
        else:
            entries.append(
                _build_machine_entry(
                    install_id="local",
                    label="this computer",
                    is_self=True,
                    is_master=True,
                    state="self",
                    live=True,
                    age_seconds=0,
                    load=local_load,
                    pressure={},
                    agents_section=local_agents,
                )
            )

        entries.sort(key=lambda m: (0 if m["is_self"] else (1 if m["live"] else 2), m["label"].lower(), m["install_id"]))
        return entries

    def read(self, max_age: float = 0.0) -> Dict[str, Any]:
        now_mono = self._mono()
        if max_age > 0.0:
            with self._lock:
                if self._last_payload is not None and (now_mono - self._last_sampled_at) < max_age:
                    return self._last_payload

        entries = self._collect_machines_raw()
        ts = int(self._clock())
        now_mono = self._mono()

        with self._lock:
            record_point = (now_mono - self._last_history_at) >= HISTORY_MIN_INTERVAL_S or not self._pack_history
            if record_point:
                self._last_history_at = now_mono
                pack_point_machines: Dict[str, float] = {}
                live_ids = {m["install_id"] for m in entries}
                for stale_id in [iid for iid in self._machine_history if iid not in live_ids]:
                    self._machine_history.pop(stale_id, None)

                for m in entries:
                    iid = m["install_id"]
                    hist = self._machine_history.setdefault(iid, deque(maxlen=MAX_HISTORY))
                    if m["live"]:
                        top_agents = {a["key"]: a["cpu_pct"] for a in m["agents"][:HISTORY_TOP_AGENTS]}
                        hist.append({
                            "ts": ts,
                            "cpu_percent": m["cpu_percent"],
                            "carnivore_cpu_pct": m["carnivore_cpu_pct"],
                            "agents": top_agents,
                        })
                        if m["cpu_percent"] is not None:
                            pack_point_machines[iid] = m["cpu_percent"]
                avg_cpu = (
                    round(sum(pack_point_machines.values()) / len(pack_point_machines), 1)
                    if pack_point_machines
                    else None
                )
                self._pack_history.append({
                    "ts": ts,
                    "avg_cpu_pct": avg_cpu,
                    "machines": pack_point_machines,
                })

            machines_out: List[Dict[str, Any]] = []
            for m in entries:
                copy_m = dict(m)
                copy_m["history"] = list(self._machine_history.get(m["install_id"], ()))
                machines_out.append(copy_m)

            reporting = [m for m in machines_out if m["live"]]
            cpu_vals = [m["cpu_percent"] for m in reporting if m["cpu_percent"] is not None]
            cores_vals = [m["cores"] for m in reporting if m["cores"] is not None]
            pack_summary = {
                "machine_count": len(machines_out),
                "reporting_count": len(reporting),
                "total_cores": sum(cores_vals) if cores_vals else None,
                "avg_cpu_pct": round(sum(cpu_vals) / len(cpu_vals), 1) if cpu_vals else None,
                "total_carnivore_cpu_pct": round(sum(m["carnivore_cpu_pct"] for m in reporting), 1),
                "total_carnivore_rss_mb": round(sum(m["carnivore_rss_mb"] for m in reporting), 1),
                "total_agents": sum(m["agent_count"] for m in reporting),
                "history": list(self._pack_history),
            }
            payload = {
                "ts": ts,
                "pack_mode": len(machines_out) > 1,
                "pack_summary": pack_summary,
                "machines": machines_out,
            }
            self._last_payload = payload
            self._last_sampled_at = now_mono
            return payload

    def clear_history(self) -> None:
        with self._lock:
            self._last_payload = None
            self._last_sampled_at = -1e9
