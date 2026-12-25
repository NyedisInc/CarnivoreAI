
from __future__ import annotations

import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import baseline_phases as phases
from perf_client import PerfClient
from perf_env import PerfServer
from perf_stats import summarize
from run_baseline import _idle_sample, _measure_in_browser, _start_background_sessions

AGENTS = 30
WINDOW_METRICS = ("window", "open", "switch", "typing")
SETTLE_S = 5.0
_MB = {"K": 1 / 1024, "M": 1.0, "G": 1024.0}


def memory_mb(pid: int) -> Optional[float]:
    status = Path(f"/proc/{pid}/status")
    try:
        if status.exists():
            return round(sum(int(kb) for kb in re.findall(r"^Vm(?:RSS|Swap):\s+(\d+) kB", status.read_text(), re.M)) / 1024, 1) or None
        out = subprocess.run(["top", "-l", "1", "-pid", str(pid), "-stats", "pid,mem"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    row = re.search(rf"^{pid}\s+([\d.]+)([KMG])", out, re.M)
    return round(float(row[1]) * _MB[row[2]], 1) if row else None


def _window_memory_mb(run: phases.BaselineRun) -> Optional[float]:
    run.context.new_cdp_session(run.page).send("HeapProfiler.collectGarbage")
    found = run.context.browser.new_browser_cdp_session().send("SystemInfo.getProcessInfo")["processInfo"]
    sizes = [memory_mb(p["id"]) for p in found if p["type"] == "renderer"]
    return max((mb for mb in sizes if mb is not None), default=None)


def _window_phases(run: phases.BaselineRun) -> None:
    for phase in (phases.phase_startup_cold, phases.phase_entry_session, phases.phase_launch_cold):
        phase(run)
    try:
        phases.phase_typing(run)
    except Exception as exc:  # noqa: BLE001
        run.result["typing_error"] = f"{type(exc).__name__}: {exc}"
    for phase in (phases.phase_entry_cold, phases.phase_switch):
        phase(run)
    run.result["window_mb"] = phases.safe_step("window memory", lambda: _window_memory_mb(run), None)


def _window(server: PerfServer, client: PerfClient, run_tag: str) -> dict:
    raw: dict[str, Any] = {}
    error = "no samples"
    try:
        import perf_browser
        _measure_in_browser(perf_browser, raw, False, run_tag, server, client, run_phases=_window_phases)
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"

    def timed(samples: Optional[list], missed: int = 0, why: str = error) -> dict:
        return {"error": why, "measured": 0} if samples is None else {"measured": len(samples), "missed": missed, "p50_ms": summarize(samples).p50,
                                                                                     "max_ms": max(samples, default=None)}

    load, missed = raw.get("first_load"), raw.get("missed", {})
    return {"window": {"measured": 1, "api_calls": load["api_calls"], "page_mb": load["file_bytes"] / 1048576,
                       "memory_mb": raw.get("window_mb"), "raw": raw} if load else timed(None),
            "open": timed(raw.get("entry_cold_ms"), missed.get("entry_cold", 0)),
            "switch": timed(raw.get("session_switch_warm_ms"), missed.get("session_switch_warm", 0)),
            "typing": timed(raw.get("typing_warm", {}).get("total"), why=raw.get("typing_error", error))}


def measure_many(idle_seconds: float) -> dict:
    run_tag = uuid.uuid4().hex[:8]
    try:
        with PerfServer() as server:
            server.start()
            client = PerfClient(server.base_url, server.totp_secret)
            try:
                client.login()
                client.mark_account_welcome_seen()
                _start_background_sessions(server, client, AGENTS + 2, run_tag)
                time.sleep(SETTLE_S)
                idle = _idle_sample(server.pid, idle_seconds)
                many = {"measured": 1, "agents": len(client.list_sessions()), "cpu_percent": idle["cpu_percent"], "memory_mb": memory_mb(server.pid)}
                if many["agents"] != AGENTS:
                    many = {"error": f"{many['agents']} agents running, not {AGENTS}", "measured": 0}
                return {"many": many, **_window(server, client, run_tag)}
            finally:
                client.close()
    except Exception as exc:  # noqa: BLE001
        print(f"30 agent server failed: {exc}", file=sys.stderr)
        return dict.fromkeys(("many", *WINDOW_METRICS), {"error": f"{type(exc).__name__}: {exc}", "measured": 0})
