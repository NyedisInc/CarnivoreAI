
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

BUDGET_MAX_LOAD_1M = 4.0
MAX_GROWTH_PERCENT = 15.0


@dataclass(frozen=True)
class Item:

    key: str
    name: str
    unit: str
    metric: str
    field: str
    budget: Optional[float] = None
    may_grow: bool = False
    note: str = ""

    def read(self, results: dict) -> Optional[float]:
        res = results.get(self.metric)
        return res.get(self.field) if _ok(res) else None

    def failed_tries(self, results: dict) -> str:
        res = results.get(self.metric) or {}
        return f"{res['missed']} of {res['missed'] + res['measured']} tries never came through" if res.get("missed") else ""

    def why_missing(self, results: dict) -> str:
        error = (results.get(self.metric) or {}).get("error")
        return str(error).strip().splitlines()[0][:160] if error else self.failed_tries(results) or "no samples"


ITEMS = (
    Item("echo_p50", "echo p50", "ms", "keystroke", "p50_ms", 8.0),
    Item("echo_p95", "echo p95", "ms", "keystroke", "p95_ms", 16.0),
    Item("burst_stall", "50 MB burst stall", "ms", "burst", "longest_gap_ms", 250.0, note=" (WS frame gap, not pane paint)"),
    Item("burst_closes", "50 MB burst, viewers closed for overflow (4429)", "", "burst", "overflow_closes", 0.0),
    Item("boot", "cold engine boot", "s", "boot", "health_median_s", 2.5),
    Item("open_agent", "opening an agent p50", "ms", "open", "p50_ms", 1000.0, note=" (click to a terminal that takes keys)"),
    Item("api_calls", "API calls at the page load", "", "window", "api_calls", 70.0),
    Item("idle_cpu", "idle server cpu at 30 agents", "% of a core", "many", "cpu_percent", 3.0),
    Item("switch_agent", "switching back to an agent p50", "ms", "switch", "p50_ms"),
    Item("key_to_paint", "key to painted letter p50", "ms", "typing", "p50_ms"),
    Item("page_mb", "files of the page load, unpacked", "MB", "window", "page_mb"),
    Item("server_mb", "server memory at 30 agents", "MB", "many", "memory_mb", may_grow=True),
    Item("window_mb", "window memory", "MB", "window", "memory_mb", may_grow=True),
)

UNMEASURED = (
    ("echo p95 at loadavg about 10", "needs the control-mode input path and a loaded run; budget mode refuses above load 4"),
)
TRACKED = ("renderer memory per full pane",)


def _ok(res: Optional[dict]) -> bool:
    return bool(res) and not res.get("error") and (res.get("measured") or 0) > (res.get("missed") or 0)


def amount(value: float, unit: str) -> str:
    text = f"{value:.0f}" if abs(value) >= 100 else f"{value:.3g}"
    return f"{text}{'' if unit.startswith('%') or not unit else ' '}{unit}"


def _line(item: Item, results: dict) -> str:
    value, failed = item.read(results), item.failed_tries(results)
    if value is None:
        return f"{item.name}: not measured ({item.why_missing(results)})" + (" [tracked, no target]" if item.budget is None else "")
    if item.budget is None:
        return f"{item.name}: {amount(value, item.unit)}, tracked, no target" + (f" ({failed})" if failed else "")
    return f"{item.name}: {value:g} {item.unit}".rstrip() + f" <= {item.budget:g} {item.unit}".rstrip() + (
        f" {'pass' if value <= item.budget and not failed else 'fail'}{f' ({failed})' if failed else ''}{item.note}")


def budget_lines(results: dict) -> list[str]:
    out = [_line(item, results) for item in ITEMS]
    out += [f"{name}: not measured ({why})" for name, why in UNMEASURED]
    out += [f"{name}: tracked, no target, not measured" for name in TRACKED]
    return out


def budget_exit_code(lines: list[str]) -> int:
    targeted = [ln for ln in lines if "tracked, no target" not in ln]
    return 0 if targeted and all(ln.endswith("pass") or " pass (" in ln for ln in targeted) else 1
